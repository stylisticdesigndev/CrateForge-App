import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Archive,
  ArrowRight,
  Box,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Cloud,
  Download,
  ExternalLink,
  Folder,
  FolderOpen,
  GitMerge,
  HardDrive,
  KeyRound,
  Layers,
  Library,
  ListMusic,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  Pause,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Repeat,
  RotateCcw,
  Search,
  Settings2,
  ShieldCheck,
  Shuffle,
  SkipBack,
  SkipForward,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Undo2,
  UploadCloud,
  Volume2,
  Wand2,
  X,
} from 'lucide-react';
import {
  BackupPreviewResponse,
  BackupStatusResponse,
  callBridge,
  CloudAuthStatus,
  CloudRemoteBackupFile,
  DashboardStateResponse,
  GenreAliasRecord,
  GenreSuggestionItem,
  GenreSuggestResponse,
  MergeTaxonomyPreviewResponse,
  MergeTaxonomyResponse,
  MergeTaxonomySource,
  RestoreBackupResponse,
  SeratoCrateInfo,
  SynthesizedCrateResult,
  TrackRecord,
  UndoMergeTaxonomyResponse,
} from './lib/bridgeClient';
import AudioVetterView from './components/AudioVetterView';
import type { VetterStateResponse } from './lib/vetterTypes';
import crateforgeLogo from './assets/crateforge-logo.png';
import crateforgeMark from './assets/crateforge-mark.png';

type WorkspaceView = 'library' | 'synthesizer' | 'ingest' | 'streaming' | 'crate_detail' | 'backup' | 'vetter';

interface PromoPreset {
  filename: string;
  title: string;
  artist: string;
  bpm: number;
  musical_key: string;
  primary_genre: string;
  subgenre: string;
}

const PROMO_DROP_PRESETS: PromoPreset[] = [
  {
    filename: 'Peggy_Gou_Nanana_Club_Dub.mp3',
    title: '(It Goes Like) Nanana [Club Dub]',
    artist: 'Peggy Gou',
    bpm: 126.0,
    musical_key: '5A',
    primary_genre: 'House',
    subgenre: 'Classic House',
  },
  {
    filename: 'Disclosure_You_And_Me_Rivo_Extended.mp3',
    title: 'You & Me (Rivo Extended Afro Mix)',
    artist: 'Disclosure & Eliza Doolittle',
    bpm: 123.0,
    musical_key: '4A',
    primary_genre: 'House',
    subgenre: 'Afro House',
  },
  {
    filename: 'Four_Tet_Baby_Warehouse_Dub.mp3',
    title: 'Baby (Peak Warehouse Tool)',
    artist: 'Four Tet',
    bpm: 136.0,
    musical_key: '8A',
    primary_genre: 'Techno',
    subgenre: 'Peak Time',
  },
  {
    filename: 'Fred_Again_Leavemealone_174_VIP.mp3',
    title: 'leavemealone (174 Liquid VIP)',
    artist: 'Fred again.. & Baby Keem',
    bpm: 174.0,
    musical_key: '9A',
    primary_genre: 'Electronic',
    subgenre: 'Liquid',
  },
];

const CONVERSATIONAL_PRESETS = [
  {
    label: 'Sunset Deep & Afro House  5A',
    prompt: 'Build a 121-126 BPM warm sunset Deep House & Afro House set in 5A',
    crateName: 'Sunset Rooftop 5A',
  },
  {
    label: 'Warehouse Techno & Acid  135+ BPM',
    prompt: 'Peak time warehouse Techno & Acid 135+ BPM in 8A',
    crateName: 'Warehouse Peak 8A',
  },
  {
    label: 'Soulful Classic & Nu-Disco  6A',
    prompt: 'Warm vocal Classic House & Nu-Disco groove 120-126 BPM in 6A',
    crateName: 'Soulful Vocal Select 6A',
  },
  {
    label: '174 BPM Liquid DnB Rollers  9A',
    prompt: 'Fast 170-176 BPM Liquid Drum & Bass soulful breakbeat rollers in 9A',
    crateName: 'Liquid Horizons 9A',
  },
];

const sortSubs = (arr: string[]) =>
  [...arr].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base', numeric: true }));

const sortTaxonomyMap = (tax: Record<string, string[]>): Record<string, string[]> => {
  const keyMap = new Map<string, string>();
  const combined: Record<string, string[]> = {};
  for (const [rawK, rawSubs] of Object.entries(tax)) {
    const cleanK = rawK.trim();
    if (!cleanK) continue;
    const lowK = cleanK.toLowerCase();
    const canonK = keyMap.get(lowK) || cleanK;
    keyMap.set(lowK, canonK);
    if (!combined[canonK]) combined[canonK] = [];
    if (Array.isArray(rawSubs)) {
      combined[canonK].push(...rawSubs);
    }
  }
  const sortedKeys = Object.keys(combined).sort((a, b) =>
    a.localeCompare(b, undefined, { sensitivity: 'base', numeric: true })
  );
  const out: Record<string, string[]> = {};
  for (const k of sortedKeys) {
    const seen = new Set<string>();
    const deduped: string[] = [];
    for (const s of combined[k]) {
      const cleanS = String(s || '').trim();
      if (cleanS && !seen.has(cleanS.toLowerCase())) {
        seen.add(cleanS.toLowerCase());
        deduped.push(cleanS);
      }
    }
    out[k] = deduped.length > 0 ? sortSubs(deduped) : ['General'];
  }
  return out;
};

const CANONICAL_PRIMARY_GENRES = [
  'Afro',
  'Blues',
  'Country / Folk',
  'Dancehall',
  'Disco',
  'DJ Tools',
  'Downtempo / Lo-Fi',
  'Electronic',
  'Funk / Soul',
  'Gospel',
  'Hip-Hop',
  'House',
  'Jazz',
  'Latin',
  'Pop',
  'R&B',
  'Reggae',
  'Rock',
  'Soundtrack / Holiday',
  'Techno',
] as const;

const REFERENCE_GENRE_TAXONOMY: Record<string, string[]> = sortTaxonomyMap({
  Afro: [
    'Afrobeats & Afro-Pop',
    'Amapiano & Log Drum Grooves',
    'Afro-House & Diaspora',
    'Baile Funk & Global Percussion',
    'Afro House',
    'Afrobeats',
    'Amapiano',
    'General',
  ],
  Blues: [
    'Classic Blues',
    'Electric & Soul Blues',
    'Chicago Blues',
    'Delta Blues',
    'Electric Blues',
    'General',
  ],
  'Country / Folk': ['Country', 'Folk & Acoustic', 'Singer-Songwriter'],
  Dancehall: ['Classic & 90s Dancehall', 'Modern Dancehall & Bashment', 'General'],
  Disco: [
    '70s Classic Disco',
    '80s Boogie & Post-Disco',
    'Nu-Disco & Edits',
    'Boogie / Funk',
    'Classic Disco',
    'Nu-Disco',
  ],
  'DJ Tools': [
    'DJ Tools, Intros & Transitions',
    'Remixes, Blends & Club Edits',
    'Acapellas & Vocal Stems',
  ],
  'Downtempo / Lo-Fi': [
    'Trip-Hop, Lo-Fi & Chill Beats',
    'Instrumentals & Beat Tapes',
    'Soulection & Future Beats',
  ],
  Electronic: [
    'EDM & Festival Mainstage',
    'Drum & Bass (Liquid, Jungle & Jump-Up)',
    'UK Garage & 2-Step',
    'Bmore, Jersey Club & Juke',
    'Electro, Dubstep & Future Bass',
    'Trance & Progressive',
    '2-Step',
    'Bassline',
    'Drum & Bass',
    'Jungle',
    'Liquid',
    'Neurofunk',
    'Rollers',
    'Speed Garage',
    'UK Garage',
  ],
  'Funk / Soul': [
    'Classic Soul & 70s Funk',
    'Crate Digging: Funk & Drum Breaks',
    'Motown & Oldies',
    'Classic Soul',
    'Soul',
  ],
  Gospel: ['Traditional & Contemporary Gospel', 'Christian & Inspirational'],
  'Hip-Hop': [
    'Golden Era & 90s Hip-Hop',
    'Mainstream & Contemporary Rap',
    'Boom Bap, Jazz Rap & Lyricism',
    'Dirty South & Southern Anthems',
    'Twerk, Bounce & Freaknik',
    'West Coast Classics & G-Funk',
    'East Coast Foundation',
    "90's / Golden Era",
    'Boom Bap',
    'Gangsta Rap',
    'General',
    'Lyrical Lounge',
    'Party / Club Rap',
    'R&B Edit',
    'Rap Caviar',
    'Trap / Club Rap',
  ],
  House: [
    'Soulful, Deep & Jazzy House',
    'Progressive, Electro & Mainstage House',
    'Classic 80s/90s House & Club',
    'Afro House',
    'Classic House',
    'Deep House',
    'Funk & Jazz House',
    'General',
    'Minimal',
    'Soulful / Jazz House',
    'Soulful House',
    'Tech House',
    'Tropical / UK Funky',
  ],
  Jazz: [
    'Acoustic & Spiritual Jazz',
    'Jazz-Funk & Fusion',
    'Big Band & Swing',
    'Fusion Jazz',
    'General',
    'Nu-Jazz',
  ],
  Latin: [
    'Reggaeton & Urbano',
    'Moombahton & Latin Club',
    'Salsa, Bachata & Mambo',
    'Reggaeton',
  ],
  Pop: [
    '70s & 80s Pop Classics',
    '90s/00s Throwbacks & Top 40 Pop',
    'Modern Pop & Electropop',
    'General',
    'Indie-Pop',
    'Mainstream Pop',
  ],
  'R&B': [
    'Contemporary & Mainstream R&B',
    'Neo-Soul & Modern Moods',
    '90s R&B & New Jack Swing',
    'Slow Jams & After Hours',
    '2000s R&B',
    '80’s R&B',
    "90's R&B",
    'Contemporary R&B',
    'General',
    'Japanese R&B',
    'Mainstream R&B',
    'Neo-Soul',
    'New Jack Swing',
    'Nu-Soul',
    'Slow Jams / Bump n Grind',
  ],
  Reggae: ['Roots Reggae & Dub', 'Lovers Rock & Reggae Fusion'],
  Rock: [
    'Classic & Arena Rock',
    'Alternative & Alternative Rock',
    'Punk & Post-Punk',
    'Indie & Indie Rock',
    'Alternative',
    'Fusion Rock',
    'General',
    'Indie',
    'Indie Soul',
    'New Wave',
  ],
  'Soundtrack / Holiday': [
    'Holiday & Christmas',
    'Halloween & Party Themes',
    'Movie Soundtracks & TV Themes',
  ],
  Techno: [
    'Detroit & Classic Techno',
    'Peak-Time & Melodic Techno',
    'Acid',
    'Industrial',
    'Melodic Techno',
    'Minimal',
    'Peak Time',
  ],
});

const DEFAULT_GENRE_TAXONOMY: Record<string, string[]> = {};

const normalizeLegacyGenrePair = (
  rawGenre?: string | null,
  rawSubgenre?: string | null,
  tax: Record<string, string[]> = DEFAULT_GENRE_TAXONOMY
): { genre: string; subgenre: string } => {
  const gClean = (rawGenre || '').trim();
  const sgClean = (rawSubgenre || '').trim();
  if (!gClean) {
    const firstG = Object.keys(tax)[0] || '';
    return { genre: firstG, subgenre: (tax[firstG] || [])[0] || '' };
  }
  const gLow = gClean.toLowerCase();
  const sgLow = sgClean.toLowerCase();

  const pickSub = (parent: string, cands: string[]): string => {
    const allowed = tax[parent] || REFERENCE_GENRE_TAXONOMY[parent] || [];
    for (const c of cands) {
      if (!c) continue;
      const exact = allowed.find((s) => s.toLowerCase() === c.toLowerCase());
      if (exact) return exact;
    }
    for (const c of cands) {
      if (!c) continue;
      const cl = c.toLowerCase();
      const fuzzy = allowed.find((s) => s.toLowerCase().includes(cl) || cl.includes(s.toLowerCase()));
      if (fuzzy) return fuzzy;
    }
    return allowed[0] || cands.find(Boolean) || '';
  };

  const canonicalMatch = CANONICAL_PRIMARY_GENRES.find((cg) => cg.toLowerCase() === gLow);
  if (canonicalMatch) {
    const aliasSub =
      canonicalMatch === 'R&B' && sgLow === '90s r&b'
        ? "90's R&B"
        : canonicalMatch === 'Hip-Hop' && sgLow === '90s / golden era'
        ? "90's / Golden Era"
        : sgClean;
    return { genre: canonicalMatch, subgenre: pickSub(canonicalMatch, [aliasSub]) };
  }

  if (gLow === 'afrobeats / amapiano' || gLow === 'amapiano' || gLow === 'afrobeats') {
    const cands =
      gLow === 'amapiano'
        ? ['Amapiano & Log Drum Grooves', 'Amapiano']
        : sgLow
        ? [sgClean, 'Afrobeats & Afro-Pop']
        : ['Afrobeats & Afro-Pop', 'Afrobeats'];
    return { genre: 'Afro', subgenre: pickSub('Afro', cands) };
  }
  if (gLow === 'edm') {
    return {
      genre: 'Electronic',
      subgenre: pickSub('Electronic', sgLow && sgLow !== 'general' ? [sgClean, 'EDM & Festival Mainstage'] : ['EDM & Festival Mainstage']),
    };
  }
  if (gLow === 'drum & bass' || gLow === 'drum and bass' || gLow === 'dnb') {
    return {
      genre: 'Electronic',
      subgenre: pickSub('Electronic', [sgClean, 'Drum & Bass (Liquid, Jungle & Jump-Up)']),
    };
  }
  if (gLow === 'uk garage' || gLow === 'ukg') {
    return {
      genre: 'Electronic',
      subgenre: pickSub('Electronic', [sgClean, 'UK Garage & 2-Step']),
    };
  }
  if (gLow === 'indie') {
    return {
      genre: 'Rock',
      subgenre: pickSub('Rock', sgLow && sgLow !== 'general' ? [sgClean, 'Indie & Indie Rock'] : ['Indie & Indie Rock']),
    };
  }
  if (gLow === 'alternative' || gLow === 'alternative/punk') {
    return {
      genre: 'Rock',
      subgenre: pickSub('Rock', gLow.includes('punk') || sgLow.includes('punk') ? ['Punk & Post-Punk'] : ['Alternative & Alternative Rock']),
    };
  }
  if (gLow === 'r&b / soul' || gLow === 'funk / soul / r&b' || gLow === 'funk - soul - r&b' || gLow === 'r&b - soul') {
    if (sgLow === 'soul' || sgLow.includes('funk') || sgLow.includes('classic soul') || sgLow.includes('motown')) {
      return { genre: 'Funk / Soul', subgenre: pickSub('Funk / Soul', [sgClean, 'Classic Soul & 70s Funk']) };
    }
    return { genre: 'R&B', subgenre: pickSub('R&B', [sgClean, 'Contemporary & Mainstream R&B']) };
  }
  if (gLow === 'caribbean') {
    if (sgLow.includes('reggae') || sgLow.includes('roots') || sgLow.includes('lovers')) {
      return { genre: 'Reggae', subgenre: pickSub('Reggae', [sgClean, 'Roots Reggae & Dub']) };
    }
    return { genre: 'Dancehall', subgenre: pickSub('Dancehall', [sgClean, 'Modern Dancehall & Bashment']) };
  }

  return { genre: gClean, subgenre: sgClean || pickSub(gClean, []) };
};

const normalizeAndMergeTaxonomy = (
  rawTax?: Record<string, string[]> | null
): Record<string, string[]> => {
  const merged: Record<string, string[]> = {};
  for (const g of CANONICAL_PRIMARY_GENRES) {
    merged[g] = [...(REFERENCE_GENRE_TAXONOMY[g] || [])];
  }
  if (rawTax && typeof rawTax === 'object') {
    for (const [rawG, rawSubs] of Object.entries(rawTax)) {
      if (!Array.isArray(rawSubs)) continue;
      for (const rawSub of rawSubs) {
        const cleanSub = String(rawSub || '').trim();
        if (!cleanSub) continue;
        const { genre: mappedG, subgenre: mappedSub } = normalizeLegacyGenrePair(rawG, cleanSub, merged);
        if (merged[mappedG]) {
          const toAdd =
            rawG.trim().toLowerCase() === mappedG.toLowerCase() ? mappedSub || cleanSub : cleanSub;
          if (
            toAdd &&
            toAdd.toLowerCase() !== 'general' &&
            !merged[mappedG].includes(toAdd) &&
            !(mappedG === 'R&B' && toAdd.toLowerCase() === '90s r&b') &&
            !(mappedG === 'Hip-Hop' && toAdd.toLowerCase() === '90s / golden era')
          ) {
            merged[mappedG].push(toAdd);
          }
        }
      }
    }
  }
  return sortTaxonomyMap(merged);
};

const toSafeAliasToken = (val: string): string =>
  val.trim().replace(/[/\\:]+/g, ' - ').replace(/\s+/g, ' ').trim();

const resolveGenreAliasClient = (
  rawGenre: string,
  rawSubgenre: string,
  aliases: GenreAliasRecord[]
): { genre: string; subgenre: string } => {
  let g = (rawGenre || '').trim();
  let sg = (rawSubgenre || '').trim();
  if (!g && !sg) return { genre: '', subgenre: '' };
  if (!aliases || aliases.length === 0) return { genre: g, subgenre: sg };

  const byKey = new Map<string, GenreAliasRecord>();
  const bySubOnly = new Map<string, GenreAliasRecord[]>();
  for (const row of aliases) {
    const srcG = (row.source_genre || '').trim();
    const srcSg = (row.source_subgenre || '').trim();
    const key = `${srcG.toLowerCase()}::${srcSg.toLowerCase()}`;
    byKey.set(key, row);
    if (srcG) {
      const safeG = toSafeAliasToken(srcG);
      if (srcSg) {
        const safeSg = toSafeAliasToken(srcSg);
        const safeKey = `${safeG.toLowerCase()}::${safeSg.toLowerCase()}`;
        if (!byKey.has(safeKey)) byKey.set(safeKey, row);
      } else {
        const safeKey = `${safeG.toLowerCase()}::`;
        if (!byKey.has(safeKey)) byKey.set(safeKey, row);
      }
    }
    if (srcSg) {
      const list = bySubOnly.get(srcSg.toLowerCase()) || [];
      list.push(row);
      bySubOnly.set(srcSg.toLowerCase(), list);
    }
  }

  const visited = new Set<string>();
  for (let hop = 0; hop < 8; hop += 1) {
    const stateKey = `${g.toLowerCase()}::${sg.toLowerCase()}`;
    if (visited.has(stateKey)) break;
    visited.add(stateKey);

    let matched: GenreAliasRecord | undefined;
    if (sg) {
      matched =
        byKey.get(`${g.toLowerCase()}::${sg.toLowerCase()}`) ||
        byKey.get(`${toSafeAliasToken(g).toLowerCase()}::${toSafeAliasToken(sg).toLowerCase()}`);
    }
    if (matched) {
      const nextG = (matched.target_genre || '').trim() || g;
      const nextSg = (matched.target_subgenre || '').trim() || sg;
      if (`${nextG.toLowerCase()}::${nextSg.toLowerCase()}` === stateKey) break;
      g = nextG;
      sg = nextSg;
      continue;
    }

    matched =
      byKey.get(`${g.toLowerCase()}::`) ||
      byKey.get(`${toSafeAliasToken(g).toLowerCase()}::`);
    if (matched) {
      const nextG = (matched.target_genre || '').trim() || g;
      const tgtSg = (matched.target_subgenre || '').trim();
      const nextSg = tgtSg || sg;
      if (`${nextG.toLowerCase()}::${nextSg.toLowerCase()}` === stateKey) break;
      g = nextG;
      sg = nextSg;
      continue;
    }

    if (!sg && g) {
      const subMatches = bySubOnly.get(g.toLowerCase()) || [];
      const uniq = new Set(
        subMatches
          .filter((r) => (r.target_genre || '').trim())
          .map((r) => `${r.target_genre.trim()}::${(r.target_subgenre || '').trim()}`)
      );
      if (uniq.size === 1) {
        const [only] = Array.from(uniq);
        const [nextG, nextSg] = only.split('::');
        if (`${nextG.toLowerCase()}::${nextSg.toLowerCase()}` !== stateKey) {
          g = nextG;
          sg = nextSg;
          continue;
        }
      }
    }
    break;
  }
  return { genre: g, subgenre: sg };
};

const pruneAliasedTaxonomy = (
  taxonomy: Record<string, string[]>,
  aliases: GenreAliasRecord[]
): Record<string, string[]> => {
  const working: Record<string, string[]> = {};
  const keyByLow = new Map<string, string>();
  for (const [rawG, rawSubs] of Object.entries(taxonomy || {})) {
    const cleanG = rawG.trim();
    if (!cleanG) continue;
    const canonG = keyByLow.get(cleanG.toLowerCase()) || cleanG;
    keyByLow.set(cleanG.toLowerCase(), canonG);
    if (!working[canonG]) working[canonG] = [];
    if (Array.isArray(rawSubs)) {
      for (const s of rawSubs) {
        const cs = String(s || '').trim();
        if (cs) working[canonG].push(cs);
      }
    }
  }

  for (const row of aliases || []) {
    const srcG = (row.source_genre || '').trim();
    const srcSg = (row.source_subgenre || '').trim();
    const tgtG = (row.target_genre || '').trim();
    const tgtSg = (row.target_subgenre || '').trim();
    if (!srcG || !tgtG) continue;

    const resolved = resolveGenreAliasClient(tgtG, tgtSg, aliases);
    const effTgtG = resolved.genre || tgtG;
    const effTgtSg = resolved.subgenre || tgtSg;
    const tgtKey = keyByLow.get(effTgtG.toLowerCase()) || effTgtG;
    keyByLow.set(effTgtG.toLowerCase(), tgtKey);

    if (!srcSg) {
      const srcKey = keyByLow.get(srcG.toLowerCase());
      if (srcKey && srcKey.toLowerCase() === tgtKey.toLowerCase()) continue;
      if (!working[tgtKey]) working[tgtKey] = [];
      if (srcKey && working[srcKey]) {
        const oldSubs = working[srcKey];
        delete working[srcKey];
        keyByLow.delete(srcG.toLowerCase());
        if (!effTgtSg) {
          working[tgtKey].push(...oldSubs);
        }
      }
      if (effTgtSg && !working[tgtKey].some((s) => s.toLowerCase() === effTgtSg.toLowerCase())) {
        working[tgtKey].push(effTgtSg);
      }
    } else {
      const srcKey = keyByLow.get(srcG.toLowerCase());
      if (srcKey && working[srcKey]) {
        working[srcKey] = working[srcKey].filter(
          (s) =>
            s.toLowerCase() !== srcSg.toLowerCase() ||
            (srcKey.toLowerCase() === tgtKey.toLowerCase() &&
              s.toLowerCase() === effTgtSg.toLowerCase())
        );
        if (working[srcKey].length === 0) working[srcKey] = ['General'];
      }
      if (!working[tgtKey]) working[tgtKey] = [];
      if (effTgtSg && !working[tgtKey].some((s) => s.toLowerCase() === effTgtSg.toLowerCase())) {
        working[tgtKey].push(effTgtSg);
      }
    }
  }

  return sortTaxonomyMap(working);
};

interface StreamingServiceInfo {
  provider: 'tidal' | 'apple_music' | 'beatport' | 'beatsource' | 'soundcloud';
  label: string;
  connected: boolean;
  track_count: number;
  playlist_count: number;
  sqlite_path: string;
}

interface StreamingPlaylistInfo {
  container_id: number;
  name: string;
  track_count: number;
  portable_id?: string;
}

interface StreamingBrowserTrack {
  asset_id: number;
  provider: 'tidal' | 'apple_music' | 'beatport' | 'beatsource' | 'soundcloud';
  track_id: string;
  cloud_id: string;
  portable_id: string;
  artist: string;
  title: string;
  album: string;
  current_serato_genre: string;
  bpm: number;
  musical_key: string;
  camelot_code: string;
  proposed_genre: string;
  proposed_subgenre: string;
  already_imported?: boolean;
  crateforge_track_id?: number | null;
}

const CAMELOT_SPOKES = ['1A', '2A', '3A', '4A', '5A', '6A', '7A', '8A', '9A', '10A', '11A', '12A'];

const COVER_GRADIENTS = [
  'from-[#2a2d33] to-[#121316]',
  'from-[#2d2a26] to-[#121110]',
  'from-[#1e2a30] to-[#0e1214]',
  'from-[#2a2f38] to-[#121417]',
  'from-[#24202e] to-[#0e0d12]',
  'from-[#1b2a33] to-[#0b0e11]',
];

function getCoverGradient(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i++) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return COVER_GRADIENTS[hash % COVER_GRADIENTS.length];
}

function getCoverMonogram(title: string, artist: string): string {
  const words = `${artist} ${title}`
    .replace(/[^a-zA-Z0-9\s]/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length >= 2) {
    return `${words[0][0]}${words[1][0]}`.toUpperCase();
  }
  if (words.length === 1) {
    return words[0].slice(0, 2).toUpperCase();
  }
  return 'CF';
}

function getTrackSourceMeta(
  sourceType: 'local' | 'streaming',
  cloudId?: string | null
): { code: string; label: string } {
  if (sourceType === 'local') return { code: 'L', label: 'Local APFS' };
  if (cloudId?.startsWith('apple_music')) return { code: 'A', label: 'Apple Music' };
  if (cloudId?.startsWith('beatport')) return { code: 'B', label: 'Beatport' };
  if (cloudId?.startsWith('beatsource')) return { code: 'B', label: 'Beatsource' };
  if (cloudId?.startsWith('soundcloud')) return { code: 'S', label: 'SoundCloud' };
  return { code: 'T', label: 'TIDAL' };
}

export default function App() {
  const [activeView, setActiveViewRaw] = useState<WorkspaceView>(() => {
    const param = new URLSearchParams(window.location.search).get('view');
    if (
      param === 'library' ||
      param === 'ingest' ||
      param === 'synthesizer' ||
      param === 'streaming' ||
      param === 'crate_detail' ||
      param === 'backup' ||
      param === 'vetter'
    ) {
      return param;
    }
    const saved = localStorage.getItem('crateforge_active_view');
    if (
      saved === 'streaming' ||
      saved === 'synthesizer' ||
      saved === 'ingest' ||
      saved === 'library' ||
      saved === 'crate_detail' ||
      saved === 'backup' ||
      saved === 'vetter'
    ) {
      return saved as WorkspaceView;
    }
    return 'library';
  });

  const [selectedCrateInspector, setSelectedCrateInspector] = useState<string | null>(null);
  const [navState, setNavState] = useState<{
    entries: Array<{ view: WorkspaceView; crate: string | null }>;
    index: number;
  }>(() => ({
    entries: [{ view: activeView, crate: null }],
    index: 0,
  }));

  const navigateTo = (v: WorkspaceView, crateFile?: string | null) => {
    try {
      localStorage.setItem('crateforge_active_view', v);
    } catch {
      // ignore
    }
    const nextCrate =
      v === 'crate_detail' ? (crateFile !== undefined ? crateFile : selectedCrateInspector) : null;
    if (v === 'crate_detail' && crateFile !== undefined) {
      setSelectedCrateInspector(crateFile);
    }
    setActiveViewRaw(v);
    setNavState((prev) => {
      const current = prev.entries[prev.index];
      if (current && current.view === v && current.crate === nextCrate) {
        return prev;
      }
      const nextEntries = [...prev.entries.slice(0, prev.index + 1), { view: v, crate: nextCrate }];
      return { entries: nextEntries, index: nextEntries.length - 1 };
    });
  };

  const setActiveView = (v: WorkspaceView) => navigateTo(v);

  const canGoBack = navState.index > 0;
  const canGoForward = navState.index < navState.entries.length - 1;

  const handleNavBack = () => {
    if (navState.index <= 0) return;
    const targetIndex = navState.index - 1;
    const entry = navState.entries[targetIndex];
    if (!entry) return;
    try {
      localStorage.setItem('crateforge_active_view', entry.view);
    } catch {
      // ignore
    }
    if (entry.view === 'crate_detail' && entry.crate) {
      setSelectedCrateInspector(entry.crate);
    }
    setActiveViewRaw(entry.view);
    setNavState((prev) => ({ ...prev, index: targetIndex }));
  };

  const handleNavForward = () => {
    if (navState.index >= navState.entries.length - 1) return;
    const targetIndex = navState.index + 1;
    const entry = navState.entries[targetIndex];
    if (!entry) return;
    try {
      localStorage.setItem('crateforge_active_view', entry.view);
    } catch {
      // ignore
    }
    if (entry.view === 'crate_detail' && entry.crate) {
      setSelectedCrateInspector(entry.crate);
    }
    setActiveViewRaw(entry.view);
    setNavState((prev) => ({ ...prev, index: targetIndex }));
  };
  const [sidebarCollapsed, setSidebarCollapsedState] = useState<boolean>(() => {
    try {
      return localStorage.getItem('crateforge_sidebar_collapsed') === '1';
    } catch {
      return false;
    }
  });
  const setSidebarCollapsed = (collapsed: boolean | ((prev: boolean) => boolean)) => {
    setSidebarCollapsedState((prev) => {
      const next = typeof collapsed === 'function' ? collapsed(prev) : collapsed;
      try {
        localStorage.setItem('crateforge_sidebar_collapsed', next ? '1' : '0');
      } catch {}
      return next;
    });
  };
  const [tracks, setTracks] = useState<TrackRecord[]>([]);
  const [seratoCrates, setSeratoCrates] = useState<SeratoCrateInfo[]>([]);
  const [stats, setStats] = useState<DashboardStateResponse['stats']>({
    total_tracks: 0,
    local_tracks: 0,
    streaming_tracks: 0,
    average_bpm: 126.0,
    genre_breakdown: [],
    recent_exports: [],
  });
  const [paths, setPaths] = useState({
    library_root: '~/Music/DJ Library',
    serato_subcrates: '~/Music/_Serato_/Subcrates',
    sqlite_db: 'db/library.db',
  });

  // Search & Filter State
  const [libraryTab, setLibraryTabState] = useState<'queue' | 'done' | 'all'>(() => {
    try {
      const saved = localStorage.getItem('crateforge_library_tab');
      if (saved === 'queue' || saved === 'done' || saved === 'all') return saved;
    } catch {}
    return 'done';
  });

  const setLibraryTab = (tab: 'queue' | 'done' | 'all') => {
    try {
      localStorage.setItem('crateforge_library_tab', tab);
    } catch {}
    setLibraryTabState(tab);
  };
  const [searchQuery, setSearchQuery] = useState('');
  const [sourceFilter, setSourceFilter] = useState<'all' | 'local' | 'streaming'>('all');
  const [genreFilter, setGenreFilter] = useState<string>('ALL');
  const [camelotFilter, setCamelotFilter] = useState<string | null>(null);

  // Ingestion State
  const [isDragging, setIsDragging] = useState(false);
  const [ingestStage, setIngestStage] = useState<number>(5);
  const [lastIngested, setLastIngested] = useState<{
    routed_path: string;
    primary_m3u8: string;
    subgenre_m3u8: string;
    parent_crate: string;
    subgenre_crate: string;
    track: TrackRecord | null;
    engine: string;
  } | null>(null);
  const [customFilepath, setCustomFilepath] = useState('');

  // Tag Review & Sub-Genre Override Drawer State
  const [isTagReviewDrawerOpen, setIsTagReviewDrawerOpen] = useState(false);
  const bpmInputRef = useRef<HTMLInputElement | null>(null);
  const drawerHeadingId = useId();
  const [selectedTrack, setSelectedTrack] = useState<TrackRecord | null>(null);
  const [overrideGenre, setOverrideGenre] = useState('');
  const [overrideSubgenre, setOverrideSubgenre] = useState('');
  const [overrideBpm, setOverrideBpm] = useState<string>('');
  const [tapTimes, setTapTimes] = useState<number[]>([]);
  const [tapCount, setTapCount] = useState<number>(0);
  const [isTappingFeedback, setIsTappingFeedback] = useState<boolean>(false);
  const [isSavingOverride, setIsSavingOverride] = useState(false);

  // Track-Vibe & Knowledge Genre Suggestion State
  const [isSuggestingGenre, setIsSuggestingGenre] = useState(false);
  const [trackSuggestions, setTrackSuggestions] = useState<GenreSuggestResponse | null>(null);
  const suggestRequestKeyRef = useRef<string>('');
  const [suggestingStreamKey, setSuggestingStreamKey] = useState<string | null>(null);

  // Right-click Context Menu on Created Crates
  const [crateContextMenu, setCrateContextMenu] = useState<{
    x: number;
    y: number;
    itemType: 'genre' | 'subgenre';
    name: string;
    parentGenre?: string;
    cratePath?: string;
  } | null>(null);

  // Horizontal Table Scroll Indicator State
  const libraryTableRef = useRef<HTMLDivElement | null>(null);
  const [canScrollLeft, setCanScrollLeft] = useState(false);
  const [canScrollRight, setCanScrollRight] = useState(false);

  const checkTableScroll = (el: HTMLElement | null) => {
    if (!el) return;
    const { scrollLeft, scrollWidth, clientWidth } = el;
    setCanScrollLeft(scrollLeft > 10);
    setCanScrollRight(scrollLeft + clientWidth < scrollWidth - 10);
  };

  // Library Track Selection & Removal State
  const [selectedLibraryIds, setSelectedLibraryIds] = useState<Record<number, boolean>>({});
  const [deleteTrackModal, setDeleteTrackModal] = useState<{
    type: 'single' | 'batch' | 'all';
    track?: TrackRecord;
    ids?: number[];
    count?: number;
  } | null>(null);
  const [isDeletingTracks, setIsDeletingTracks] = useState(false);

  // Conversational Crate Builder + Bring Your Own AI Model (BYOM) State
  const [nlPrompt, setNlPrompt] = useState(CONVERSATIONAL_PRESETS[0].prompt);
  const [customCrateName, setCustomCrateName] = useState(CONVERSATIONAL_PRESETS[0].crateName);
  const [isSynthesizing, setIsSynthesizing] = useState(false);
  const [synthResult, setSynthResult] = useState<SynthesizedCrateResult | null>(null);
  const [aiProvider, setAiProvider] = useState<string>(
    () => localStorage.getItem('crateforge_ai_provider') || 'local'
  );
  const [aiModel, setAiModel] = useState<string>(
    () => localStorage.getItem('crateforge_ai_model') || 'local-80d-harmonic'
  );
  const [aiApiKey, setAiApiKey] = useState<string>(
    () => localStorage.getItem('crateforge_ai_key') || ''
  );
  const [aiBaseUrl, setAiBaseUrl] = useState<string>(
    () => localStorage.getItem('crateforge_ai_baseurl') || ''
  );

  // Serato Streaming Services Browser State (TIDAL, Apple Music, Beatport, Beatsource, SoundCloud)
  const [isSyncingStreaming, setIsSyncingStreaming] = useState(false);
  const [streamProvider, setStreamProvider] = useState<
    'tidal' | 'apple_music' | 'beatport' | 'beatsource' | 'soundcloud'
  >('tidal');
  const [streamServices, setStreamServices] = useState<StreamingServiceInfo[]>([]);
  const [streamPlaylists, setStreamPlaylists] = useState<StreamingPlaylistInfo[]>([]);
  const [selectedStreamPlaylistId, setSelectedStreamPlaylistId] = useState<number | null>(null);
  const [streamSearchQuery, setStreamSearchQuery] = useState('');
  const [streamGenreFilter, setStreamGenreFilter] = useState<string>('all');
  const [streamStatusFilter, setStreamStatusFilter] = useState<'all' | 'labeled' | 'unlabeled'>('all');
  const [streamBrowserTracks, setStreamBrowserTracks] = useState<StreamingBrowserTrack[]>([]);
  const [streamPage, setStreamPage] = useState<number>(1);
  const [streamPageSize, setStreamPageSize] = useState<number>(250);
  const [isLoadingStreamBrowser, setIsLoadingStreamBrowser] = useState(false);
  const [selectedStreamKeys, setSelectedStreamKeys] = useState<Record<string, boolean>>({});
  const [streamDraftTags, setStreamDraftTags] = useState<
    Record<string, { genre: string; subgenre: string }>
  >({});
  const [toastMessage, setToastMessage] = useState<string | null>(null);
  const [toastAction, setToastAction] = useState<{ label: string; onClick: () => void } | null>(null);
  const [toastPaused, setToastPaused] = useState(false);
  const toastTimerRef = useRef<number | null>(null);
  const [genreAliases, setGenreAliases] = useState<GenreAliasRecord[]>([]);

  // Backup, Cloud Folder Sync & Smart Restore State
  const [backupStatus, setBackupStatus] = useState<BackupStatusResponse | null>(null);
  const [isLoadingBackupStatus, setIsLoadingBackupStatus] = useState(false);
  const [autoSaveEnabled, setAutoSaveEnabled] = useState(true);
  const [pendingRelinkCount, setPendingRelinkCount] = useState(0);
  const [vetterBadge, setVetterBadge] = useState<{ pending: number; running: boolean }>({
    pending: 0,
    running: false,
  });
  const vetterPrevCompletedRef = useRef<number | null>(null);
  const [isCreatingBackup, setIsCreatingBackup] = useState(false);
  const [restoreTargetPath, setRestoreTargetPath] = useState<string | null>(null);
  const [restoreContent, setRestoreContent] = useState<string | null>(null);
  const [restoreSourceLabel, setRestoreSourceLabel] = useState<string>('');
  const [restorePreview, setRestorePreview] = useState<BackupPreviewResponse | null>(null);
  const [restoreSearchDirs, setRestoreSearchDirs] = useState<string[]>([]);
  const [restoreFileMode, setRestoreFileMode] = useState<'copy' | 'move'>('copy');
  const [restoreMergeMode, setRestoreMergeMode] = useState<'merge' | 'replace'>('merge');
  const [restoreSyncSerato, setRestoreSyncSerato] = useState(true);
  const [isRestoringBackup, setIsRestoringBackup] = useState(false);
  const [isRelinkingPending, setIsRelinkingPending] = useState(false);
  const [lastRestoreReport, setLastRestoreReport] = useState<RestoreBackupResponse | null>(null);
  const [cloudAuth, setCloudAuth] = useState<CloudAuthStatus | null>(null);
  const [cloudAutoSync, setCloudAutoSync] = useState(false);
  const [cloudRemoteFiles, setCloudRemoteFiles] = useState<
    Record<'google_drive' | 'dropbox', CloudRemoteBackupFile[]>
  >({ google_drive: [], dropbox: [] });
  const [cloudClientInputs, setCloudClientInputs] = useState<{
    google_drive: { client_id: string; client_secret: string };
    dropbox: { client_id: string; client_secret: string };
  }>({
    google_drive: { client_id: '', client_secret: '' },
    dropbox: { client_id: '', client_secret: '' },
  });
  const [expandedCloudSetup, setExpandedCloudSetup] = useState<Record<string, boolean>>({});
  const [cloudBusyProvider, setCloudBusyProvider] = useState<string | null>(null);
  const taxonomyMountedRef = useRef(false);

  // Dynamic Genre & Sub-Genre Taxonomy State (normalized to the 20 canonical Primary Genres)
  const [genreTaxonomy, setGenreTaxonomy] = useState<Record<string, string[]>>(() => {
    try {
      const saved = localStorage.getItem('crateforge_custom_taxonomy');
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && typeof parsed === 'object' && Object.keys(parsed).length > 0) {
          const sanitized: Record<string, string[]> = {};
          for (const [k, v] of Object.entries(parsed)) {
            if (Array.isArray(v)) {
              sanitized[k] = v;
            }
          }
          if (Object.keys(sanitized).length > 0) {
            const cleaned = sortTaxonomyMap(sanitized);
            try {
              localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(cleaned));
            } catch {
              // ignore quota error
            }
            return cleaned;
          }
        }
      }
    } catch (e) {
      console.error('Failed to load custom taxonomy', e);
    }
    return DEFAULT_GENRE_TAXONOMY;
  });

  const sortedGenreNames = useMemo(() => sortSubs(Object.keys(genreTaxonomy)), [genreTaxonomy]);
  const genreTaxonomyRef = useRef<Record<string, string[]>>(genreTaxonomy);
  useEffect(() => {
    genreTaxonomyRef.current = genreTaxonomy;
  }, [genreTaxonomy]);

  // Modal State for adding custom Genre & Sub-genre
  const [showAddGenreModal, setShowAddGenreModal] = useState(false);
  const [newGenreInput, setNewGenreInput] = useState('');
  const [targetRowForNewGenre, setTargetRowForNewGenre] = useState<string | null>(null);

  const [showAddSubgenreModal, setShowAddSubgenreModal] = useState(false);
  const [selectedParentGenreForSub, setSelectedParentGenreForSub] = useState<string>(
    () => sortedGenreNames[0] || ''
  );
  const [newSubgenreInput, setNewSubgenreInput] = useState('');
  const [targetRowForNewSub, setTargetRowForNewSub] = useState<string | null>(null);

  // Batch Labeling Modal State
  const [showBatchLabelModal, setShowBatchLabelModal] = useState(false);
  const [batchLabelTarget, setBatchLabelTarget] = useState<'library' | 'streaming'>('library');
  const [batchGenre, setBatchGenre] = useState<string>('');
  const [batchSubgenre, setBatchSubgenre] = useState<string>('');
  const [isApplyingBatchLabel, setIsApplyingBatchLabel] = useState(false);

  // Multi-Track Smart Suggestion Review Modal State
  const [showSmartSuggestModal, setShowSmartSuggestModal] = useState(false);
  const [isRunningBatchSuggest, setIsRunningBatchSuggest] = useState(false);
  const [isApplyingBatchSuggestions, setIsApplyingBatchSuggestions] = useState(false);
  const [batchSuggestItems, setBatchSuggestItems] = useState<
    Array<{
      track: TrackRecord;
      response: GenreSuggestResponse;
      selectedIdx: number;
      approved: boolean;
    }>
  >([]);

  // Manage Taxonomy Modal & Deletion Warning State
  const [showManageTaxonomyModal, setShowManageTaxonomyModal] = useState(false);
  const [activeManageGenre, setActiveManageGenre] = useState<string>(() => sortedGenreNames[0] || '');
  const [deleteConfirmItem, setDeleteConfirmItem] = useState<{
    type: 'genre' | 'subgenre';
    genre: string;
    subgenre?: string;
  } | null>(null);
  const [deleteUsageLoading, setDeleteUsageLoading] = useState(false);
  const [deleteUsageCount, setDeleteUsageCount] = useState<number>(0);
  const [deleteUsageTracks, setDeleteUsageTracks] = useState<string[]>([]);

  // Edit Existing Genre & Sub-Genre State
  const [editingTaxonomyItem, setEditingTaxonomyItem] = useState<{
    type: 'genre' | 'subgenre';
    oldName: string;
    parentGenre?: string;
  } | null>(null);
  const [editTaxonomyInput, setEditTaxonomyInput] = useState('');
  const [isRenamingTaxonomy, setIsRenamingTaxonomy] = useState(false);

  // Bulk Merge Genres / Subgenres State
  const [mergeSelectionTier, setMergeSelectionTier] = useState<'genre' | 'subgenre' | null>(null);
  const [selectedMergeGenres, setSelectedMergeGenres] = useState<string[]>([]);
  const [selectedMergeSubgenres, setSelectedMergeSubgenres] = useState<string[]>([]);
  const [showMergeTaxonomyModal, setShowMergeTaxonomyModal] = useState(false);
  const [mergeTargetMode, setMergeTargetMode] = useState<'selected' | 'existing'>('selected');
  const [mergeTargetGenre, setMergeTargetGenre] = useState<string>('');
  const [mergeTargetSubgenre, setMergeTargetSubgenre] = useState<string>('');
  const [mergePreview, setMergePreview] = useState<MergeTaxonomyPreviewResponse | null>(null);
  const [mergePreviewLoading, setMergePreviewLoading] = useState(false);
  const [isMergingTaxonomy, setIsMergingTaxonomy] = useState(false);
  const [lastMergeUndo, setLastMergeUndo] = useState<{
    mergeId: number;
    summary: string;
    affectedTracks: number;
  } | null>(null);
  const [isUndoingMerge, setIsUndoingMerge] = useState(false);
  const mergeDialogRef = useRef<HTMLDialogElement | null>(null);
  const mergePointerDownOutsideRef = useRef(false);

  const primaryGenreCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const t of tracks) {
      const g = (t.genre || '').trim().toLowerCase();
      if (g) counts.set(g, (counts.get(g) || 0) + 1);
    }
    return counts;
  }, [tracks]);

  const subgenreCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const t of tracks) {
      const g = (t.genre || '').trim().toLowerCase();
      const sg = (t.subgenre || '').trim().toLowerCase();
      if (g && sg) {
        const key = `${g}::${sg}`;
        counts.set(key, (counts.get(key) || 0) + 1);
      }
    }
    return counts;
  }, [tracks]);

  const clearMergeSelection = () => {
    setMergeSelectionTier(null);
    setSelectedMergeGenres([]);
    setSelectedMergeSubgenres([]);
  };

  const closeManageTaxonomyModal = () => {
    setShowManageTaxonomyModal(false);
    clearMergeSelection();
  };

  const toggleMergeGenreSelection = (genreName: string) => {
    setSelectedMergeSubgenres([]);
    setSelectedMergeGenres((prev) => {
      const exists = prev.includes(genreName);
      const next = exists ? prev.filter((item) => item !== genreName) : [...prev, genreName];
      setMergeSelectionTier(next.length > 0 ? 'genre' : null);
      return next;
    });
  };

  const toggleMergeSubgenreSelection = (subName: string) => {
    setSelectedMergeGenres([]);
    setSelectedMergeSubgenres((prev) => {
      const exists = prev.includes(subName);
      const next = exists ? prev.filter((item) => item !== subName) : [...prev, subName];
      setMergeSelectionTier(next.length > 0 ? 'subgenre' : null);
      return next;
    });
  };

  const mergeSelectedCount =
    mergeSelectionTier === 'genre'
      ? selectedMergeGenres.length
      : mergeSelectionTier === 'subgenre'
      ? selectedMergeSubgenres.length
      : 0;

  const mergeSourcesPayload: MergeTaxonomySource[] = useMemo(() => {
    if (mergeSelectionTier === 'genre') {
      return selectedMergeGenres.map((g) => ({ genre: g, subgenre: '' }));
    }
    if (mergeSelectionTier === 'subgenre') {
      return selectedMergeSubgenres.map((sg) => ({ genre: activeManageGenre, subgenre: sg }));
    }
    return [];
  }, [mergeSelectionTier, selectedMergeGenres, selectedMergeSubgenres, activeManageGenre]);

  const openMergeTargetPicker = () => {
    if (mergeSelectionTier === 'genre' && selectedMergeGenres.length > 0) {
      if (selectedMergeGenres.length >= 2) {
        const bestSurvivor = [...selectedMergeGenres].sort(
          (a, b) =>
            (primaryGenreCounts.get(b.toLowerCase()) || 0) -
            (primaryGenreCounts.get(a.toLowerCase()) || 0)
        )[0];
        setMergeTargetMode('selected');
        setMergeTargetGenre(bestSurvivor);
        setMergeTargetSubgenre('');
      } else {
        const single = selectedMergeGenres[0];
        const edmHint =
          single.toLowerCase() === 'edm' && genreTaxonomy['Electronic']
            ? 'Electronic'
            : sortedGenreNames.find((g) => g.toLowerCase() !== single.toLowerCase()) ||
              sortedGenreNames[0] ||
              'Electronic';
        const subs = sortSubs(genreTaxonomy[edmHint] || []);
        const subHint =
          single.toLowerCase() === 'edm'
            ? subs.find((s) => s.toLowerCase().includes('edm')) || subs[0] || 'General'
            : subs[0] || 'General';
        setMergeTargetMode('existing');
        setMergeTargetGenre(edmHint);
        setMergeTargetSubgenre(subHint);
      }
      setShowMergeTaxonomyModal(true);
    } else if (mergeSelectionTier === 'subgenre' && selectedMergeSubgenres.length > 0) {
      if (selectedMergeSubgenres.length >= 2) {
        const bestSub = [...selectedMergeSubgenres].sort(
          (a, b) =>
            (subgenreCounts.get(`${activeManageGenre.toLowerCase()}::${b.toLowerCase()}`) || 0) -
            (subgenreCounts.get(`${activeManageGenre.toLowerCase()}::${a.toLowerCase()}`) || 0)
        )[0];
        setMergeTargetMode('selected');
        setMergeTargetGenre(activeManageGenre);
        setMergeTargetSubgenre(bestSub);
      } else {
        const singleSub = selectedMergeSubgenres[0];
        const sameParentSubs = sortSubs(
          (genreTaxonomy[activeManageGenre] || []).filter(
            (s) => s.toLowerCase() !== singleSub.toLowerCase()
          )
        );
        if (sameParentSubs.length > 0) {
          setMergeTargetMode('existing');
          setMergeTargetGenre(activeManageGenre);
          setMergeTargetSubgenre(sameParentSubs[0]);
        } else {
          const otherGenre =
            sortedGenreNames.find((g) => g.toLowerCase() !== activeManageGenre.toLowerCase()) ||
            activeManageGenre;
          const otherSubs = sortSubs(genreTaxonomy[otherGenre] || []);
          setMergeTargetMode('existing');
          setMergeTargetGenre(otherGenre);
          setMergeTargetSubgenre(otherSubs[0] || 'General');
        }
      }
      setShowMergeTaxonomyModal(true);
    }
  };

  useEffect(() => {
    const dlg = mergeDialogRef.current;
    if (!dlg) return;
    if (showMergeTaxonomyModal) {
      if (!dlg.open) {
        dlg.showModal();
      }
    } else if (dlg.open) {
      dlg.close();
    }
  }, [showMergeTaxonomyModal]);

  useEffect(() => {
    if (!showMergeTaxonomyModal || mergeSourcesPayload.length === 0 || !mergeTargetGenre) {
      setMergePreview(null);
      return;
    }
    const preserve = mergeSelectionTier === 'genre' && mergeTargetSubgenre === '';
    let cancelled = false;
    setMergePreviewLoading(true);
    void callBridge<MergeTaxonomyPreviewResponse>('preview_merge_taxonomy', {
      merge_mode: mergeSelectionTier || 'genre',
      sources: mergeSourcesPayload,
      target_genre: mergeTargetGenre,
      target_subgenre: preserve ? '' : mergeTargetSubgenre,
      preserve_subgenres: preserve,
      taxonomy: genreTaxonomy,
    })
      .then((res) => {
        if (!cancelled && res && res.ok) {
          setMergePreview(res);
        }
      })
      .catch(() => {
        if (!cancelled) setMergePreview(null);
      })
      .finally(() => {
        if (!cancelled) setMergePreviewLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    showMergeTaxonomyModal,
    mergeSelectionTier,
    mergeSourcesPayload,
    mergeTargetGenre,
    mergeTargetSubgenre,
    genreTaxonomy,
  ]);

  const promptDeleteGenre = async (genreName: string) => {
    if (!genreName) return;
    setDeleteConfirmItem({ type: 'genre', genre: genreName });
    setDeleteUsageLoading(true);
    let count = 0;
    let sample: string[] = [];
    try {
      const res = await callBridge<{
        ok: boolean;
        total_count: number;
        tracks_sample: string[];
      }>('check_taxonomy_usage', { genre: genreName });
      if (res && res.ok) {
        count = res.total_count || 0;
        sample = res.tracks_sample || [];
      }
    } catch (err) {
      console.error('Failed to check genre usage on bridge', err);
    }
    const localMatch = tracks.filter((t) => t.genre.toLowerCase() === genreName.toLowerCase());
    const streamMatch = streamBrowserTracks.filter((t) => {
      const g = streamDraftTags[t.cloud_id]?.genre || t.proposed_genre || '';
      return g.toLowerCase() === genreName.toLowerCase();
    });
    count = Math.max(count, localMatch.length + streamMatch.length);
    if (sample.length === 0) {
      sample = [...localMatch, ...streamMatch].slice(0, 5).map((t) => `${t.artist} - ${t.title}`);
    }
    setDeleteUsageCount(count);
    setDeleteUsageTracks(sample);
    setDeleteUsageLoading(false);
  };

  const promptDeleteSubgenre = async (genreName: string, subgenreName: string) => {
    if (!genreName || !subgenreName) return;
    setDeleteConfirmItem({ type: 'subgenre', genre: genreName, subgenre: subgenreName });
    setDeleteUsageLoading(true);
    let count = 0;
    let sample: string[] = [];
    try {
      const res = await callBridge<{
        ok: boolean;
        total_count: number;
        tracks_sample: string[];
      }>('check_taxonomy_usage', { genre: genreName, subgenre: subgenreName });
      if (res && res.ok) {
        count = res.total_count || 0;
        sample = res.tracks_sample || [];
      }
    } catch (err) {
      console.error('Failed to check subgenre usage on bridge', err);
    }
    const localMatch = tracks.filter(
      (t) =>
        t.genre.toLowerCase() === genreName.toLowerCase() &&
        t.subgenre.toLowerCase() === subgenreName.toLowerCase()
    );
    const streamMatch = streamBrowserTracks.filter((t) => {
      const g = streamDraftTags[t.cloud_id]?.genre || t.proposed_genre || '';
      const sg = streamDraftTags[t.cloud_id]?.subgenre || t.proposed_subgenre || '';
      return g.toLowerCase() === genreName.toLowerCase() && sg.toLowerCase() === subgenreName.toLowerCase();
    });
    count = Math.max(count, localMatch.length + streamMatch.length);
    if (sample.length === 0) {
      sample = [...localMatch, ...streamMatch].slice(0, 5).map((t) => `${t.artist} - ${t.title}`);
    }
    setDeleteUsageCount(count);
    setDeleteUsageTracks(sample);
    setDeleteUsageLoading(false);
  };

  const executeDeleteTaxonomyItem = () => {
    if (!deleteConfirmItem) return;
    if (deleteConfirmItem.type === 'genre') {
      const targetG = deleteConfirmItem.genre;
      setGenreTaxonomy((prev) => {
        const next = { ...prev };
        delete next[targetG];
        const sortedNext = sortTaxonomyMap(next);
        try {
          localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(sortedNext));
        } catch (e) {
          console.error(e);
        }
        return sortedNext;
      });
      const remaining = sortSubs(Object.keys(genreTaxonomy).filter((k) => k !== targetG));
      const fallback = remaining[0] || '';
      if (overrideGenre === targetG) {
        setOverrideGenre(fallback);
        setOverrideSubgenre(fallback ? (genreTaxonomy[fallback] || ['General'])[0] || 'General' : '');
      }
      if (selectedParentGenreForSub === targetG) {
        setSelectedParentGenreForSub(fallback);
      }
      if (activeManageGenre === targetG) {
        setActiveManageGenre(fallback);
      }
      setToastMessage(`Genre "${targetG}" removed from taxonomy list (existing tracks kept unchanged).`);
    } else if (deleteConfirmItem.type === 'subgenre' && deleteConfirmItem.subgenre) {
      const targetG = deleteConfirmItem.genre;
      const targetSub = deleteConfirmItem.subgenre;
      setGenreTaxonomy((prev) => {
        const next = { ...prev };
        if (next[targetG]) {
          next[targetG] = next[targetG].filter((s) => s !== targetSub);
          if (next[targetG].length === 0) {
            next[targetG] = ['General'];
          }
        }
        const sortedNext = sortTaxonomyMap(next);
        try {
          localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(sortedNext));
        } catch (e) {
          console.error(e);
        }
        return sortedNext;
      });
      if (overrideGenre === targetG && overrideSubgenre === targetSub) {
        const remaining = sortSubs((genreTaxonomy[targetG] || []).filter((s) => s !== targetSub));
        setOverrideSubgenre(remaining[0] || 'General');
      }
      setToastMessage(`Sub-genre "${targetSub}" removed from ${targetG} (existing tracks kept unchanged).`);
    }
    setDeleteConfirmItem(null);
  };

  const handleResetTaxonomyToDefaults = () => {
    setGenreTaxonomy(DEFAULT_GENRE_TAXONOMY);
    try {
      localStorage.removeItem('crateforge_custom_taxonomy');
    } catch (e) {
      console.error(e);
    }
    setActiveManageGenre('');
    setSelectedParentGenreForSub('');
    clearMergeSelection();
    setToastMessage('Taxonomy reset to defaults (existing tracks kept unchanged).');
  };

  const handleConfirmRenameTaxonomy = async () => {
    if (!editingTaxonomyItem) return;
    const cleanNew = editTaxonomyInput.trim();
    const { type, oldName, parentGenre } = editingTaxonomyItem;
    if (!cleanNew || cleanNew === oldName) {
      setEditingTaxonomyItem(null);
      return;
    }

    const toSafeCrateToken = (val: string) =>
      val.trim().replace(/[/\\:]+/g, ' - ').replace(/\s+/g, ' ').trim();

    setIsRenamingTaxonomy(true);
    try {
      const res = await callBridge<{ ok: boolean; affected_tracks: number }>('rename_taxonomy_item', {
        item_type: type,
        old_name: oldName,
        new_name: cleanNew,
        parent_genre: parentGenre,
      });

      if (res && res.ok) {
        setGenreTaxonomy((prev) => {
          const next = { ...prev };
          if (type === 'genre') {
            const existingOldSubs = next[oldName] || ['General'];
            const existingNewSubs = next[cleanNew] || [];
            delete next[oldName];
            next[cleanNew] = Array.from(new Set([...existingNewSubs, ...existingOldSubs]));
          } else if (type === 'subgenre' && parentGenre && next[parentGenre]) {
            next[parentGenre] = Array.from(
              new Set(next[parentGenre].map((sg) => (sg === oldName ? cleanNew : sg)))
            );
          }
          const sortedNext = sortTaxonomyMap(next);
          try {
            localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(sortedNext));
          } catch (err) {
            console.error(err);
          }
          return sortedNext;
        });

        if (type === 'genre') {
          if (activeManageGenre === oldName) setActiveManageGenre(cleanNew);
          if (selectedParentGenreForSub === oldName) setSelectedParentGenreForSub(cleanNew);
          if (overrideGenre === oldName) setOverrideGenre(cleanNew);
          if (batchGenre === oldName) setBatchGenre(cleanNew);
          setStreamDraftTags((prev) => {
            const updated: typeof prev = {};
            for (const [k, v] of Object.entries(prev)) {
              updated[k] = v.genre === oldName ? { ...v, genre: cleanNew } : v;
            }
            return updated;
          });
          const oldTok = toSafeCrateToken(oldName);
          const newTok = toSafeCrateToken(cleanNew);
          setSelectedCrateInspector((prev) => {
            if (!prev) return prev;
            if (prev === `${oldTok}.crate`) return `${newTok}.crate`;
            if (prev.startsWith(`${oldTok}%%`)) return `${newTok}%%${prev.slice(oldTok.length + 2)}`;
            return prev;
          });
        } else if (type === 'subgenre' && parentGenre) {
          if (overrideGenre === parentGenre && overrideSubgenre === oldName) {
            setOverrideSubgenre(cleanNew);
          }
          if (batchGenre === parentGenre && batchSubgenre === oldName) {
            setBatchSubgenre(cleanNew);
          }
          setStreamDraftTags((prev) => {
            const updated: typeof prev = {};
            for (const [k, v] of Object.entries(prev)) {
              updated[k] =
                v.genre === parentGenre && v.subgenre === oldName
                  ? { ...v, subgenre: cleanNew }
                  : v;
            }
            return updated;
          });
          const pTok = toSafeCrateToken(parentGenre);
          const oldSubTok = toSafeCrateToken(oldName);
          const newSubTok = toSafeCrateToken(cleanNew);
          setSelectedCrateInspector((prev) =>
            prev === `${pTok}%%${oldSubTok}.crate` ? `${pTok}%%${newSubTok}.crate` : prev
          );
        }

        await refreshDashboard();
        if (streamBrowserTracks.length > 0) {
          await loadStreamingBrowser(
            streamProvider,
            selectedStreamPlaylistId,
            streamSearchQuery,
            streamGenreFilter,
            streamStatusFilter,
            true
          );
        }
        triggerToast(
          `Renamed "${oldName}" to "${cleanNew}" (${res.affected_tracks || 0} tracks updated)`
        );
        setEditingTaxonomyItem(null);
      }
    } catch (err) {
      triggerToast(`Failed to rename: ${String(err)}`);
    } finally {
      setIsRenamingTaxonomy(false);
    }
  };

  const handleConfirmMergeTaxonomy = async () => {
    if (!mergePreview || !mergePreview.valid || mergeSourcesPayload.length === 0) return;
    const preserve = mergeSelectionTier === 'genre' && mergeTargetSubgenre === '';
    setIsMergingTaxonomy(true);
    try {
      const res = await callBridge<MergeTaxonomyResponse>('merge_taxonomy_items', {
        merge_mode: mergeSelectionTier || 'genre',
        sources: mergeSourcesPayload,
        target_genre: mergeTargetGenre,
        target_subgenre: preserve ? '' : mergeTargetSubgenre,
        preserve_subgenres: preserve,
        taxonomy: genreTaxonomy,
        sync_serato: true,
      });
      if (!res || !res.ok) {
        triggerToast(res?.error || 'Failed to merge selected tags.');
        return;
      }

      const nextTax = sortTaxonomyMap(res.taxonomy || {});
      setGenreTaxonomy(nextTax);
      setGenreAliases(res.aliases || []);
      try {
        localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(nextTax));
      } catch {
        // ignore quota error
      }

      const nextAliases = res.aliases || [];
      const mergedTargetG = res.target_genre || mergeTargetGenre;
      const mergedTargetSg = res.target_subgenre || mergeTargetSubgenre;

      const remapPair = (g: string, sg: string) =>
        resolveGenreAliasClient(g, sg, nextAliases);

      if (!nextTax[activeManageGenre]) {
        setActiveManageGenre(mergedTargetG);
      }
      if (genreFilter !== 'ALL' && !nextTax[genreFilter]) {
        const remapped = remapPair(genreFilter, '');
        setGenreFilter(nextTax[remapped.genre] ? remapped.genre : 'ALL');
      }
      if (selectedParentGenreForSub && !nextTax[selectedParentGenreForSub]) {
        setSelectedParentGenreForSub(mergedTargetG);
      }
      const remappedOverride = remapPair(overrideGenre, overrideSubgenre);
      if (remappedOverride.genre !== overrideGenre || remappedOverride.subgenre !== overrideSubgenre) {
        setOverrideGenre(remappedOverride.genre);
        const availSubs = nextTax[remappedOverride.genre] || ['General'];
        setOverrideSubgenre(
          remappedOverride.subgenre && availSubs.includes(remappedOverride.subgenre)
            ? remappedOverride.subgenre
            : availSubs[0] || 'General'
        );
      }
      const remappedBatch = remapPair(batchGenre, batchSubgenre);
      if (remappedBatch.genre !== batchGenre || remappedBatch.subgenre !== batchSubgenre) {
        setBatchGenre(remappedBatch.genre);
        const availSubs = nextTax[remappedBatch.genre] || ['General'];
        setBatchSubgenre(
          remappedBatch.subgenre && availSubs.includes(remappedBatch.subgenre)
            ? remappedBatch.subgenre
            : availSubs[0] || 'General'
        );
      }
      setStreamDraftTags((prev) => {
        const updated: typeof prev = {};
        for (const [k, v] of Object.entries(prev)) {
          const r = remapPair(v.genre, v.subgenre);
          updated[k] = {
            genre: r.genre,
            subgenre: r.subgenre || (nextTax[r.genre] || ['General'])[0] || 'General',
          };
        }
        return updated;
      });
      setSelectedCrateInspector((prev) => {
        if (!prev) return prev;
        const tokG = toSafeAliasToken(mergedTargetG);
        const tokSg = mergedTargetSg ? toSafeAliasToken(mergedTargetSg) : '';
        for (const src of mergeSourcesPayload) {
          const srcTokG = toSafeAliasToken(src.genre);
          const srcTokSg = src.subgenre ? toSafeAliasToken(src.subgenre) : '';
          if (mergeSelectionTier === 'genre') {
            if (prev === `${srcTokG}.crate` || prev.startsWith(`${srcTokG}%%`)) {
              return tokSg ? `${tokG}%%${tokSg}.crate` : `${tokG}.crate`;
            }
          } else if (srcTokSg && prev === `${srcTokG}%%${srcTokSg}.crate`) {
            return tokSg ? `${tokG}%%${tokSg}.crate` : `${tokG}.crate`;
          }
        }
        return prev;
      });

      clearMergeSelection();
      setShowMergeTaxonomyModal(false);

      const targetDisplay = preserve
        ? `${mergedTargetG} (child sub-genres preserved)`
        : `${mergedTargetG} - ${mergedTargetSg}`;
      const summaryText = `Merged ${res.source_labels.join(', ')} into ${targetDisplay} (${res.affected_tracks} track${res.affected_tracks === 1 ? '' : 's'} updated)`;
      setLastMergeUndo({
        mergeId: res.merge_id,
        summary: summaryText,
        affectedTracks: res.affected_tracks,
      });

      await refreshDashboard();
      if (streamBrowserTracks.length > 0) {
        await loadStreamingBrowser(
          streamProvider,
          selectedStreamPlaylistId,
          streamSearchQuery,
          streamGenreFilter,
          streamStatusFilter,
          true
        );
      }

      triggerToast(summaryText, {
        label: 'Undo',
        onClick: () => void handleUndoTaxonomyMerge(res.merge_id),
      });
    } catch (err) {
      triggerToast(`Merge failed: ${String(err)}`);
    } finally {
      setIsMergingTaxonomy(false);
    }
  };

  const handleUndoTaxonomyMerge = async (mergeId?: number) => {
    const targetMergeId = mergeId ?? lastMergeUndo?.mergeId;
    if (!targetMergeId || isUndoingMerge) return;
    setIsUndoingMerge(true);
    try {
      const res = await callBridge<UndoMergeTaxonomyResponse>('undo_taxonomy_merge', {
        merge_id: targetMergeId,
        sync_serato: true,
      });
      if (!res || !res.ok) {
        triggerToast(res?.error || 'Could not undo merge.');
        return;
      }
      const restoredTax = sortTaxonomyMap(res.taxonomy || {});
      setGenreTaxonomy(restoredTax);
      setGenreAliases(res.aliases || []);
      try {
        localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(restoredTax));
      } catch {
        // ignore quota error
      }
      setLastMergeUndo(null);
      await refreshDashboard();
      if (streamBrowserTracks.length > 0) {
        await loadStreamingBrowser(
          streamProvider,
          selectedStreamPlaylistId,
          streamSearchQuery,
          streamGenreFilter,
          streamStatusFilter,
          true
        );
      }
      triggerToast(
        `Merge undone — restored ${res.restored_tracks} track${res.restored_tracks === 1 ? '' : 's'} and original taxonomy tags.`
      );
    } catch (err) {
      triggerToast(`Undo failed: ${String(err)}`);
    } finally {
      setIsUndoingMerge(false);
    }
  };

  const handleAddNewGenre = (name: string, targetKey?: string | null) => {
    const clean = name.trim();
    if (!clean) return;
    setGenreTaxonomy((prev) => {
      const next = { ...prev };
      if (!next[clean]) {
        next[clean] = ['General'];
      }
      const sortedNext = sortTaxonomyMap(next);
      try {
        localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(sortedNext));
      } catch (err) {
        console.error(err);
      }
      return sortedNext;
    });

    setActiveManageGenre((prev) => (!prev || !genreTaxonomy[prev] ? clean : prev));
    setSelectedParentGenreForSub((prev) => (!prev || !genreTaxonomy[prev] ? clean : prev));

    if (targetKey === 'override') {
      setOverrideGenre(clean);
      setOverrideSubgenre('General');
    } else if (targetKey === 'batch') {
      setBatchGenre(clean);
      setBatchSubgenre('General');
    } else if (targetKey) {
      setStreamDraftTags((prev) => ({
        ...prev,
        [targetKey]: { genre: clean, subgenre: 'General' },
      }));
    }
    setShowAddGenreModal(false);
    setNewGenreInput('');
    setToastMessage(`Genre "${clean}" added to taxonomy!`);
  };

  const handleAddNewSubgenre = (parentGenre: string, subName: string, targetKey?: string | null) => {
    const cleanSub = subName.trim();
    if (!cleanSub || !parentGenre) return;
    setGenreTaxonomy((prev) => {
      const next = { ...prev };
      const currentList = next[parentGenre] || [];
      if (!currentList.includes(cleanSub)) {
        next[parentGenre] = [...currentList, cleanSub];
      }
      const sortedNext = sortTaxonomyMap(next);
      try {
        localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(sortedNext));
      } catch (err) {
        console.error(err);
      }
      return sortedNext;
    });

    setActiveManageGenre((prev) => (!prev || !genreTaxonomy[prev] ? parentGenre : prev));

    if (targetKey === 'override') {
      setOverrideSubgenre(cleanSub);
    } else if (targetKey === 'batch') {
      setBatchSubgenre(cleanSub);
    } else if (targetKey) {
      setStreamDraftTags((prev) => ({
        ...prev,
        [targetKey]: { genre: parentGenre, subgenre: cleanSub },
      }));
    }
    setShowAddSubgenreModal(false);
    setNewSubgenreInput('');
    setToastMessage(`Sub-genre "${cleanSub}" added under ${parentGenre}!`);
  };

  // In-App Audio Preview Player State
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playingTrack, setPlayingTrack] = useState<TrackRecord | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [shuffleMode, setShuffleMode] = useState(false);
  const [repeatMode, setRepeatMode] = useState(false);
  const [autoAdvance, setAutoAdvanceState] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem('crateforge_auto_advance');
      return saved === null ? true : saved === '1';
    } catch {
      return true;
    }
  });
  const setAutoAdvance = (val: boolean | ((prev: boolean) => boolean)) => {
    setAutoAdvanceState((prev) => {
      const next = typeof val === 'function' ? val(prev) : val;
      try {
        localStorage.setItem('crateforge_auto_advance', next ? '1' : '0');
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };
  const renderAutoAdvanceToggle = (size: 'hero' | 'dock' = 'hero') => (
    <button
      type="button"
      onClick={() => setAutoAdvance((a) => !a)}
      aria-pressed={autoAdvance}
      aria-label={autoAdvance ? 'Auto-Next is on (click to pause after each track)' : 'Auto-Next is off (click to auto-advance to next track)'}
      title={
        autoAdvance
          ? 'Auto-Next ON — automatically advances to the next track when finished'
          : 'Auto-Next OFF — stops after the current track finishes'
      }
      className={
        size === 'hero'
          ? 'cf-btn-pill !px-4 cursor-pointer shrink-0'
          : 'h-[30px] px-2.5 rounded-[4px] cf-ring text-[11px] font-medium text-white inline-flex items-center gap-1.5 hover:bg-white/[0.06] transition-colors cursor-pointer shrink-0'
      }
    >
      <ListMusic
        className={`${size === 'hero' ? 'w-3.5 h-3.5' : 'w-[13px] h-[13px]'} ${
          autoAdvance ? 'text-[#3FE0F0]' : 'text-white/40'
        }`}
        aria-hidden="true"
      />
      <span className={autoAdvance ? 'text-white' : 'text-white/60'}>Auto-Next</span>
      {size === 'hero' && (
        <span
          className={`text-[10px] font-mono-tech font-bold uppercase ${
            autoAdvance ? 'text-[#3FE0F0]' : 'text-white/35'
          }`}
        >
          {autoAdvance ? 'ON' : 'OFF'}
        </span>
      )}
    </button>
  );

  // Right-Click Track Context Menu State (Show in Finder / Preview / Override)
  const contextMenuRef = useRef<HTMLDivElement | null>(null);
  const [contextMenuTrack, setContextMenuTrack] = useState<TrackRecord | null>(null);
  const [contextMenuPos, setContextMenuPos] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [collapsedParents, setCollapsedParents] = useState<Record<string, boolean>>({});

  const formatTime = (secs: number) => {
    if (!Number.isFinite(secs) || secs < 0) return '0:00';
    const m = Math.floor(secs / 60);
    const s = Math.floor(secs % 60);
    return `${m}:${s < 10 ? '0' : ''}${s}`;
  };

  const handleRevealInFinder = async (trackOrPath: TrackRecord | string) => {
    try {
      const payload =
        typeof trackOrPath === 'string'
          ? { filepath: trackOrPath }
          : { track_id: trackOrPath.id, filepath: trackOrPath.filepath };
      const res = await callBridge<{ ok: boolean; revealed_path: string }>(
        'reveal_in_finder',
        payload
      );
      if (res.ok) {
        const fname = res.revealed_path.split('/').pop() || res.revealed_path;
        triggerToast(`Opened in Finder: ${fname}`);
      }
    } catch (err) {
      triggerToast(`Finder error: ${String(err)}`);
    }
  };

  const openTrackContextMenu = (e: React.MouseEvent, track: TrackRecord) => {
    e.preventDefault();
    e.stopPropagation();
    const menuWidth = 225;
    const menuHeight = 190;
    let rawX = e.clientX;
    let rawY = e.clientY;
    if (rawX === 0 && rawY === 0 && e.currentTarget instanceof HTMLElement) {
      const rect = e.currentTarget.getBoundingClientRect();
      rawX = rect.right - menuWidth;
      rawY = rect.bottom + 4;
    }
    const clampedX = Math.max(12, Math.min(rawX, window.innerWidth - menuWidth - 12));
    const clampedY = Math.max(12, Math.min(rawY, window.innerHeight - menuHeight - 12));
    setContextMenuTrack(track);
    setContextMenuPos({ x: clampedX, y: clampedY });
  };

  const closeTrackContextMenu = () => {
    setContextMenuTrack(null);
  };

  const togglePlayTrack = (track: TrackRecord) => {
    const audio = audioRef.current;
    if (!audio) return;

    if (sameTrack(playingTrack, track)) {
      if (audio.paused) {
        void audio.play();
        setIsPlaying(true);
      } else {
        audio.pause();
        setIsPlaying(false);
      }
      return;
    }

    const qIdx = activeQueueForTransport.findIndex((t) => sameTrack(track, t));
    if (qIdx >= 0) {
      playbackQueueRef.current = activeQueueForTransport;
      playbackIndexRef.current = qIdx;
    }

    setPlayingTrack(track);
    setCurrentTime(0);
    setDuration(0);
    if (track.id > 0) {
      audio.src = `http://127.0.0.1:8765/api/audio?id=${track.id}&t=${Date.now()}`;
    } else {
      audio.src = `http://127.0.0.1:8765/api/audio?artist=${encodeURIComponent(
        track.artist
      )}&title=${encodeURIComponent(track.title)}&t=${Date.now()}`;
    }
    audio.load();
    void audio
      .play()
      .then(() => setIsPlaying(true))
      .catch(() => {
        setIsPlaying(false);
        triggerToast(`Could not load audio preview for "${track.title}".`);
      });
  };

  const streamingTrackToRecord = (item: StreamingBrowserTrack): TrackRecord => {
    const draftKey = item.cloud_id;
    const draft = streamDraftTags[draftKey] || {
      genre: item.proposed_genre,
      subgenre: item.proposed_subgenre,
    };
    return {
      id: item.crateforge_track_id || -Math.abs(item.asset_id || 1),
      filepath: item.portable_id,
      title: item.title,
      artist: item.artist,
      bpm: item.bpm || 124.0,
      musical_key: item.musical_key || '4A',
      camelot_code: item.camelot_code || '4A',
      genre: draft.genre,
      subgenre: draft.subgenre,
      energy_score: 0.72,
      source_type: 'streaming',
      cloud_id: item.cloud_id,
      textual_summary: `${item.artist} - ${item.title} (${draft.genre} / ${draft.subgenre})`,
      created_at: new Date().toISOString(),
    };
  };

  const togglePlayStreamingCandidate = (item: StreamingBrowserTrack) => {
    togglePlayTrack(streamingTrackToRecord(item));
  };

  const seekAudio = (nextTime: number) => {
    const audio = audioRef.current;
    if (!audio) return;
    const clamped = Math.max(0, Math.min(nextTime, duration || 0));
    audio.currentTime = clamped;
    setCurrentTime(clamped);
  };

  const skipAudio = (deltaSeconds: number) => {
    const audio = audioRef.current;
    if (!audio) return;
    seekAudio((audio.currentTime || 0) + deltaSeconds);
  };

  const triggerToast = (
    msg: string,
    action?: { label: string; onClick: () => void } | null
  ) => {
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    }
    setToastMessage(msg);
    setToastAction(action || null);
    setToastPaused(false);
  };

  useEffect(() => {
    if (!toastMessage || toastPaused) return;
    const durationMs = toastAction ? 8000 : 4000;
    const id = window.setTimeout(() => {
      setToastMessage(null);
      setToastAction(null);
    }, durationMs);
    toastTimerRef.current = id;
    return () => {
      window.clearTimeout(id);
      if (toastTimerRef.current === id) {
        toastTimerRef.current = null;
      }
    };
  }, [toastMessage, toastAction, toastPaused]);

  const refreshDashboard = async () => {
    try {
      const data = await callBridge<DashboardStateResponse>('dashboard_state');
      if (data.ok) {
        setTracks(data.tracks);
        setStats(data.stats);
        setSeratoCrates(data.serato_crates);
        setPaths(data.paths);
        if (data.backup_meta) {
          setAutoSaveEnabled(Boolean(data.backup_meta.auto_save_enabled));
          setPendingRelinkCount(data.backup_meta.pending_relink_count || 0);
        }

        const aliases = data.genre_aliases || [];
        setGenreAliases(aliases);

        // Reconcile persisted taxonomy with backend renames, aliases, and live track tags
        const renames = data.taxonomy_renames || [];
        let baseTax: Record<string, string[]> = {};
        try {
          const backendTax = data.backup_meta?.taxonomy;
          if (backendTax && Object.keys(backendTax).length > 0) {
            baseTax = backendTax;
          } else {
            const savedTax = localStorage.getItem('crateforge_custom_taxonomy');
            let parsedSaved: Record<string, string[]> | null = null;
            if (savedTax) {
              const parsed = JSON.parse(savedTax);
              if (parsed && typeof parsed === 'object' && Object.keys(parsed).length > 0) {
                parsedSaved = parsed as Record<string, string[]>;
              }
            }
            if (parsedSaved) {
              baseTax = parsedSaved;
            } else if (backendTax && typeof backendTax === 'object') {
              baseTax = {};
            } else {
              baseTax = { ...genreTaxonomyRef.current };
            }
          }
        } catch {
          baseTax = { ...genreTaxonomyRef.current };
        }

        const nextTax: Record<string, string[]> = {};
        for (const [k, v] of Object.entries(baseTax)) {
          if (Array.isArray(v)) {
            nextTax[k] = Array.from(new Set(v));
          }
        }

        for (const r of renames) {
          if (r.item_type === 'genre') {
            if (nextTax[r.old_name]) {
              const oldSubs = nextTax[r.old_name];
              delete nextTax[r.old_name];
              nextTax[r.new_name] = Array.from(
                new Set([...(nextTax[r.new_name] || []), ...oldSubs])
              );
            }
          } else if (r.item_type === 'subgenre' && r.parent_genre) {
            for (const k of Object.keys(nextTax)) {
              if (
                k === r.parent_genre ||
                k.startsWith(`${r.parent_genre} /`) ||
                r.parent_genre.startsWith(`${k} /`)
              ) {
                if (nextTax[k].includes(r.old_name)) {
                  nextTax[k] = Array.from(
                    new Set(nextTax[k].map((sg) => (sg === r.old_name ? r.new_name : sg)))
                  );
                }
              }
            }
          }
        }

        for (const t of data.tracks) {
          const rawG = (t.genre || '').trim();
          const rawSg = (t.subgenre || '').trim();
          if (!rawG) continue;
          const resolved = resolveGenreAliasClient(rawG, rawSg, aliases);
          const g = resolved.genre;
          const sg = resolved.subgenre;
          if (!g) continue;
          if (!nextTax[g]) nextTax[g] = [];
          if (sg && !nextTax[g].some((s) => s.toLowerCase() === sg.toLowerCase())) {
            nextTax[g] = [...nextTax[g], sg];
          }
        }

        const sortedNextTax = pruneAliasedTaxonomy(nextTax, aliases);
        try {
          localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(sortedNextTax));
        } catch {
          // ignore storage errors
        }
        setGenreTaxonomy(sortedNextTax);
        const defaultManageGenre = Object.keys(sortedNextTax)[0] || '';
        setActiveManageGenre((prev) => (prev && sortedNextTax[prev] ? prev : defaultManageGenre));
        setSelectedParentGenreForSub((prev) =>
          prev && sortedNextTax[prev] ? prev : defaultManageGenre
        );
        const qTracks = data.tracks.filter((t) => !t.genre || !t.genre.trim());
        if (qTracks.length === 0 && libraryTab === 'queue' && data.tracks.length > 0) {
          setLibraryTabState('done');
        }
        if (!selectedCrateInspector && data.serato_crates.length > 0) {
          const preferred =
            data.serato_crates.find((c) => c.filename.startsWith('CrateForge')) ||
            data.serato_crates.find((c) => c.filename.startsWith('House%%')) ||
            data.serato_crates[0];
          setSelectedCrateInspector(preferred.filename);
        }
        const latestLocal = data.tracks.find((t) => t.source_type === 'local');
        if (latestLocal) {
          if (new URLSearchParams(window.location.search).get('drawer') === '1') {
            setSelectedTrack(latestLocal);
            setOverrideGenre(latestLocal.genre);
            setOverrideSubgenre(latestLocal.subgenre);
            window.setTimeout(() => {
              setIsTagReviewDrawerOpen(true);
            }, 150);
          }
          setLastIngested((prev) =>
            prev ?? {
              routed_path: latestLocal.filepath,
              primary_m3u8: `${data.paths.library_root}/${latestLocal.genre}/${latestLocal.genre}.m3u8`,
              subgenre_m3u8: `${data.paths.library_root}/${latestLocal.genre}/${latestLocal.subgenre}/${latestLocal.subgenre}.m3u8`,
              parent_crate: `${data.paths.serato_subcrates}/${latestLocal.genre}.crate`,
              subgenre_crate: `${data.paths.serato_subcrates}/${latestLocal.genre}%%${latestLocal.subgenre}.crate`,
              track: latestLocal,
              engine: 'mutagen_id3_geob_verified',
            }
          );
        }
      }
    } catch (err) {
      console.error('Failed to load CrateForge state:', err);
    }
  };

  const refreshVetterBadge = async () => {
    try {
      const res = await callBridge<VetterStateResponse>('vetter_state');
      if (res && res.ok && res.runner) {
        const pending = (res.runner.pending_count || 0) + (res.runner.processing_count || 0);
        const running = res.runner.status === 'running';
        setVetterBadge({ pending, running });
        const completed = res.runner.completed_count || 0;
        if (vetterPrevCompletedRef.current !== null && completed > vetterPrevCompletedRef.current) {
          void refreshDashboard();
        }
        vetterPrevCompletedRef.current = completed;
      }
    } catch {
      // ignore if vetter backend unavailable
    }
  };

  useEffect(() => {
    refreshDashboard();
    void refreshVetterBadge();
    callBridge<{ ok: boolean; result: SynthesizedCrateResult }>('conversational_crate', {
      prompt: CONVERSATIONAL_PRESETS[0].prompt,
      crate_name: CONVERSATIONAL_PRESETS[0].crateName,
      export_to_serato: false,
      max_tracks: 6,
    })
      .then((res) => {
        if (res.ok) setSynthResult(res.result);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!vetterBadge.running || activeView === 'vetter') return;
    const id = window.setInterval(() => {
      void refreshVetterBadge();
    }, 1500);
    return () => window.clearInterval(id);
  }, [vetterBadge.running, activeView]);

  const loadBackupStatus = async () => {
    setIsLoadingBackupStatus(true);
    try {
      const res = await callBridge<BackupStatusResponse>('backup_status', {
        taxonomy: genreTaxonomy,
      });
      if (res.ok) {
        setBackupStatus(res);
        setAutoSaveEnabled(Boolean(res.config.auto_save_enabled));
        setCloudAutoSync(Boolean(res.config.cloud_auto_sync));
        setPendingRelinkCount(res.pending_relinks.length);
        if (res.cloud_auth) {
          setCloudAuth(res.cloud_auth);
          setCloudClientInputs({
            google_drive: {
              client_id: res.cloud_auth.providers.google_drive.client_id || '',
              client_secret: '',
            },
            dropbox: {
              client_id: res.cloud_auth.providers.dropbox.client_id || '',
              client_secret: '',
            },
          });
        }
      }
    } catch (err) {
      triggerToast(`Could not load backup status: ${String(err)}`);
    } finally {
      setIsLoadingBackupStatus(false);
    }
  };

  const handleToggleCloudAutoSync = async () => {
    const nextVal = !cloudAutoSync;
    setCloudAutoSync(nextVal);
    try {
      const res = await callBridge<{ ok: boolean; config: BackupStatusResponse['config'] }>(
        'set_backup_settings',
        { cloud_auto_sync: nextVal, taxonomy: genreTaxonomy }
      );
      if (res.ok) {
        await loadBackupStatus();
        triggerToast(
          nextVal
            ? 'Cloud Auto-Sync ON — auto-saves upload to connected Google Drive / Dropbox'
            : 'Cloud Auto-Sync OFF (local/folder mirror only)'
        );
      }
    } catch (err) {
      setCloudAutoSync(!nextVal);
      triggerToast(`Failed to update cloud auto-sync: ${String(err)}`);
    }
  };

  const handleSaveCloudCredentials = async (provider: 'google_drive' | 'dropbox') => {
    const inp = cloudClientInputs[provider];
    if (!inp.client_id.trim()) {
      triggerToast(`Enter your ${provider === 'google_drive' ? 'Google OAuth Client ID' : 'Dropbox App Key'} first.`);
      return;
    }
    setCloudBusyProvider(provider);
    try {
      const res = await callBridge<{ ok: boolean; cloud_auth: CloudAuthStatus }>('cloud_save_credentials', {
        provider,
        client_id: inp.client_id.trim(),
        client_secret: inp.client_secret.trim(),
      });
      if (res.ok) {
        setCloudAuth(res.cloud_auth);
        setExpandedCloudSetup((prev) => ({ ...prev, [provider]: false }));
        triggerToast(`Saved ${provider === 'google_drive' ? 'Google Drive' : 'Dropbox'} Client ID cleanly.`);
      }
    } catch (err) {
      triggerToast(`Could not save credentials: ${String(err)}`);
    } finally {
      setCloudBusyProvider(null);
    }
  };

  const handleConnectCloud = async (provider: 'google_drive' | 'dropbox') => {
    const inp = cloudClientInputs[provider];
    const hasSaved = Boolean(cloudAuth?.providers[provider]?.has_client_id);
    if (!hasSaved && !inp.client_id.trim()) {
      setExpandedCloudSetup((prev) => ({ ...prev, [provider]: true }));
      triggerToast(`Paste your ${provider === 'google_drive' ? 'Google Client ID' : 'Dropbox App Key'} first to sign in.`);
      return;
    }
    setCloudBusyProvider(provider);
    triggerToast(`Opening ${provider === 'google_drive' ? 'Google Drive' : 'Dropbox'} sign-in in your browser…`);
    try {
      const res = await callBridge<{ ok: boolean; cloud_auth: CloudAuthStatus }>('cloud_oauth_start', {
        provider,
        client_id: inp.client_id.trim() || undefined,
        client_secret: inp.client_secret.trim() || undefined,
      });
      if (res.ok) {
        setCloudAuth(res.cloud_auth);
        setExpandedCloudSetup((prev) => ({ ...prev, [provider]: false }));
        await handleListCloudBackups(provider, true);
        triggerToast(`Connected to ${provider === 'google_drive' ? 'Google Drive' : 'Dropbox'}!`);
      }
    } catch (err) {
      triggerToast(`Cloud sign-in failed: ${String(err)}`);
    } finally {
      setCloudBusyProvider(null);
    }
  };

  const handleDisconnectCloud = async (provider: 'google_drive' | 'dropbox') => {
    setCloudBusyProvider(provider);
    try {
      const res = await callBridge<{ ok: boolean; cloud_auth: CloudAuthStatus }>('cloud_disconnect', { provider });
      if (res.ok) {
        setCloudAuth(res.cloud_auth);
        setCloudRemoteFiles((prev) => ({ ...prev, [provider]: [] }));
        triggerToast(`Disconnected ${provider === 'google_drive' ? 'Google Drive' : 'Dropbox'}.`);
      }
    } catch (err) {
      triggerToast(`Disconnect error: ${String(err)}`);
    } finally {
      setCloudBusyProvider(null);
    }
  };

  const handleUploadBackupToCloud = async (provider: 'google_drive' | 'dropbox') => {
    setCloudBusyProvider(provider);
    try {
      const res = await callBridge<{
        ok: boolean;
        filename: string;
        remote_path: string;
        cloud_auth: CloudAuthStatus;
      }>('cloud_upload_backup', {
        provider,
        taxonomy: genreTaxonomy,
      });
      if (res.ok) {
        setCloudAuth(res.cloud_auth);
        await loadBackupStatus();
        await handleListCloudBackups(provider, true);
        triggerToast(`Uploaded ${res.filename} -> ${res.remote_path}`);
      }
    } catch (err) {
      triggerToast(`Cloud upload failed: ${String(err)}`);
    } finally {
      setCloudBusyProvider(null);
    }
  };

  const handleListCloudBackups = async (provider: 'google_drive' | 'dropbox', silent = false) => {
    if (!silent) setCloudBusyProvider(provider);
    try {
      const res = await callBridge<{ ok: boolean; files: CloudRemoteBackupFile[] }>('cloud_list_backups', {
        provider,
      });
      if (res.ok) {
        setCloudRemoteFiles((prev) => ({ ...prev, [provider]: res.files || [] }));
        if (!silent) {
          triggerToast(`Found ${(res.files || []).length} snapshot(s) in ${provider === 'google_drive' ? 'Google Drive' : 'Dropbox'}.`);
        }
      }
    } catch (err) {
      if (!silent) triggerToast(`Could not list cloud backups: ${String(err)}`);
    } finally {
      if (!silent) setCloudBusyProvider(null);
    }
  };

  const handlePreviewCloudBackup = async (file: CloudRemoteBackupFile) => {
    setCloudBusyProvider(file.provider);
    try {
      const res = await callBridge<{
        ok: boolean;
        path: string;
        preview: BackupPreviewResponse;
      }>('cloud_download_preview', {
        provider: file.provider,
        remote_id: file.id,
        filename: file.name,
        search_dirs: restoreSearchDirs,
      });
      if (res.ok && res.preview) {
        setRestoreTargetPath(res.path);
        setRestoreContent(null);
        setRestoreSourceLabel(`${file.provider === 'google_drive' ? 'Google Drive' : 'Dropbox'}: ${file.name}`);
        setRestorePreview(res.preview);
        triggerToast(`Downloaded "${file.name}" for restore preview.`);
      }
    } catch (err) {
      triggerToast(`Download failed: ${String(err)}`);
    } finally {
      setCloudBusyProvider(null);
    }
  };

  useEffect(() => {
    if (!taxonomyMountedRef.current) {
      taxonomyMountedRef.current = true;
      return;
    }
    const timer = window.setTimeout(() => {
      callBridge('sync_taxonomy', { taxonomy: genreTaxonomy }).catch(() => {});
    }, 350);
    return () => window.clearTimeout(timer);
  }, [genreTaxonomy]);

  useEffect(() => {
    if (activeView === 'backup') {
      void loadBackupStatus();
    }
  }, [activeView]);

  const handleToggleAutoSave = async (nextEnabled?: boolean) => {
    const targetVal = nextEnabled !== undefined ? nextEnabled : !autoSaveEnabled;
    setAutoSaveEnabled(targetVal);
    try {
      const res = await callBridge<{ ok: boolean; config: BackupStatusResponse['config'] }>(
        'set_backup_settings',
        {
          auto_save_enabled: targetVal,
          run_now: targetVal,
          taxonomy: genreTaxonomy,
        }
      );
      if (res.ok) {
        await loadBackupStatus();
        triggerToast(
          targetVal
            ? 'Auto-Save turned ON — library changes automatically save rolling backups'
            : 'Auto-Save turned OFF'
        );
      }
    } catch (err) {
      setAutoSaveEnabled(!targetVal);
      triggerToast(`Failed to update auto-save: ${String(err)}`);
    }
  };

  const handleChangeAutoSaveDir = async () => {
    try {
      const picked = await callBridge<{ ok: boolean; path?: string; cancelled?: boolean }>(
        'pick_folder',
        { prompt: 'Choose Auto-Save Backup Folder:' }
      );
      if (!picked.ok || !picked.path) return;
      await callBridge('set_backup_settings', {
        auto_save_dir: picked.path,
        run_now: autoSaveEnabled,
        taxonomy: genreTaxonomy,
      });
      await loadBackupStatus();
      triggerToast(`Auto-Save folder set to ${picked.path}`);
    } catch (err) {
      triggerToast(`Folder change failed: ${String(err)}`);
    }
  };

  const handleSetCloudMirrorDir = async (dirPath: string | null) => {
    try {
      await callBridge('set_backup_settings', {
        cloud_mirror_dir: dirPath,
        run_now: Boolean(dirPath && autoSaveEnabled),
        taxonomy: genreTaxonomy,
      });
      await loadBackupStatus();
      triggerToast(
        dirPath
          ? `Cloud Auto-Mirror enabled -> ${dirPath}`
          : 'Cloud Auto-Mirror disabled (local auto-save only)'
      );
    } catch (err) {
      triggerToast(`Could not update cloud mirror: ${String(err)}`);
    }
  };

  const handleCreateBackup = async (
    target: 'save_dialog' | 'auto_dir' | 'cloud_folder' | 'download',
    cloudFolder?: string
  ) => {
    setIsCreatingBackup(true);
    try {
      const res = await callBridge<{
        ok: boolean;
        cancelled?: boolean;
        path?: string;
        filename?: string;
        snapshot?: Record<string, unknown>;
        summary?: { track_count: number };
      }>('create_backup', {
        target,
        cloud_folder: cloudFolder,
        taxonomy: genreTaxonomy,
      });
      if (res.cancelled) return;
      if (target === 'download' && res.snapshot) {
        const blob = new Blob([JSON.stringify(res.snapshot, null, 2)], {
          type: 'application/json',
        });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = res.filename || 'crateforge_backup.cfbackup';
        a.click();
        URL.revokeObjectURL(url);
        triggerToast(`Downloaded backup snapshot "${res.filename}"`);
      } else if (res.ok) {
        await loadBackupStatus();
        triggerToast(
          `Saved backup (${res.summary?.track_count ?? tracks.length} tracks) -> ${res.filename || res.path}`
        );
      }
    } catch (err) {
      triggerToast(`Backup failed: ${String(err)}`);
    } finally {
      setIsCreatingBackup(false);
    }
  };

  const handlePreviewBackupPath = async (path: string, extraDirs?: string[]) => {
    try {
      const preview = await callBridge<BackupPreviewResponse>('preview_backup', {
        snapshot_path: path,
        search_dirs: extraDirs ?? restoreSearchDirs,
      });
      if (preview.ok) {
        setRestoreTargetPath(path);
        setRestoreContent(null);
        setRestoreSourceLabel(path.split('/').pop() || path);
        setRestorePreview(preview);
        setLastRestoreReport(null);
      }
    } catch (err) {
      triggerToast(`Could not read backup file: ${String(err)}`);
    }
  };

  const handlePickBackupFile = async () => {
    try {
      const res = await callBridge<{
        ok: boolean;
        cancelled?: boolean;
        path?: string;
        preview?: BackupPreviewResponse;
      }>('pick_backup_file', { search_dirs: restoreSearchDirs });
      if (res.cancelled || !res.path || !res.preview) return;
      setRestoreTargetPath(res.path);
      setRestoreContent(null);
      setRestoreSourceLabel(res.path.split('/').pop() || res.path);
      setRestorePreview(res.preview);
      setLastRestoreReport(null);
    } catch (err) {
      triggerToast(`Could not open backup: ${String(err)}`);
    }
  };

  const handleUploadBackupFileInput = async (file: File) => {
    try {
      const text = await file.text();
      const preview = await callBridge<BackupPreviewResponse>('preview_backup', {
        snapshot_content: text,
        search_dirs: restoreSearchDirs,
      });
      if (preview.ok) {
        setRestoreTargetPath(null);
        setRestoreContent(text);
        setRestoreSourceLabel(file.name);
        setRestorePreview(preview);
        setLastRestoreReport(null);
      }
    } catch (err) {
      triggerToast(`Invalid backup file: ${String(err)}`);
    }
  };

  const handleAddRestoreScanFolder = async () => {
    try {
      const picked = await callBridge<{ ok: boolean; path?: string; cancelled?: boolean }>(
        'pick_folder',
        { prompt: 'Choose Folder Containing Your Music Files:' }
      );
      if (!picked.ok || !picked.path) return;
      const nextDirs = restoreSearchDirs.includes(picked.path)
        ? restoreSearchDirs
        : [...restoreSearchDirs, picked.path];
      setRestoreSearchDirs(nextDirs);
      if (restoreTargetPath) {
        await handlePreviewBackupPath(restoreTargetPath, nextDirs);
      } else if (restoreContent) {
        const preview = await callBridge<BackupPreviewResponse>('preview_backup', {
          snapshot_content: restoreContent,
          search_dirs: nextDirs,
        });
        if (preview.ok) setRestorePreview(preview);
      }
    } catch (err) {
      triggerToast(`Folder picker error: ${String(err)}`);
    }
  };

  const handleConfirmRestoreBackup = async () => {
    if (!restoreTargetPath && !restoreContent) return;
    setIsRestoringBackup(true);
    try {
      const res = await callBridge<RestoreBackupResponse>('restore_backup', {
        snapshot_path: restoreTargetPath || undefined,
        snapshot_content: restoreContent || undefined,
        search_dirs: restoreSearchDirs,
        file_mode: restoreFileMode,
        merge_mode: restoreMergeMode,
        sync_serato: restoreSyncSerato,
      });
      if (res.ok) {
        setLastRestoreReport(res);
        setRestorePreview(null);
        if (res.taxonomy && Object.keys(res.taxonomy).length > 0) {
          setGenreTaxonomy(res.taxonomy);
          try {
            localStorage.setItem('crateforge_custom_taxonomy', JSON.stringify(res.taxonomy));
          } catch (e) {
            // ignore
          }
        }
        setPendingRelinkCount(res.pending_local || 0);
        await refreshDashboard();
        await loadBackupStatus();
        triggerToast(
          `Restored ${res.restored_local} local + ${res.restored_streaming} streaming tracks (${res.pending_local} awaiting song files)`
        );
      }
    } catch (err) {
      triggerToast(`Restore failed: ${String(err)}`);
    } finally {
      setIsRestoringBackup(false);
    }
  };

  const handleRelinkPendingTracks = async (pickNewFolder: boolean = false) => {
    let dirs = [...restoreSearchDirs];
    if (pickNewFolder) {
      try {
        const picked = await callBridge<{ ok: boolean; path?: string; cancelled?: boolean }>(
          'pick_folder',
          { prompt: 'Choose Folder Where You Added Your Songs Back:' }
        );
        if (!picked.ok || !picked.path) return;
        if (!dirs.includes(picked.path)) {
          dirs = [...dirs, picked.path];
          setRestoreSearchDirs(dirs);
        }
      } catch (err) {
        triggerToast(`Folder picker failed: ${String(err)}`);
        return;
      }
    }
    setIsRelinkingPending(true);
    try {
      const res = await callBridge<{
        ok: boolean;
        relinked_count: number;
        remaining_pending: number;
      }>('relink_pending_tracks', {
        search_dirs: dirs,
        file_mode: restoreFileMode,
        sync_serato: restoreSyncSerato,
      });
      if (res.ok) {
        setPendingRelinkCount(res.remaining_pending);
        await refreshDashboard();
        await loadBackupStatus();
        triggerToast(
          `Relinked ${res.relinked_count} track${res.relinked_count === 1 ? '' : 's'}! ${res.remaining_pending} still waiting.`
        );
      }
    } catch (err) {
      triggerToast(`Relink failed: ${String(err)}`);
    } finally {
      setIsRelinkingPending(false);
    }
  };

  useEffect(() => {
    if (!contextMenuTrack) return;

    const onOutsideMouseDown = (event: MouseEvent) => {
      if (
        contextMenuRef.current &&
        event.target instanceof Node &&
        !contextMenuRef.current.contains(event.target)
      ) {
        setContextMenuTrack(null);
      }
    };

    const onEscapeKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        setContextMenuTrack(null);
      }
    };

    window.addEventListener('mousedown', onOutsideMouseDown);
    window.addEventListener('keydown', onEscapeKey);

    let cleanupFocusGroup: (() => void) | undefined;
    if (!('focusGroup' in HTMLElement.prototype)) {
      const group = contextMenuRef.current?.querySelector<HTMLElement>('[focusgroup~="menu"]');
      if (group) {
        group.setAttribute('role', 'menu');
        const buttons = Array.from(group.querySelectorAll<HTMLButtonElement>('button:not([role])'));
        buttons.forEach((item) => item.setAttribute('role', 'menuitem'));
        if (buttons[0]) {
          buttons[0].focus({ preventScroll: true });
        }
        const onKeyDown = (event: KeyboardEvent) => {
          if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
          const items = Array.from(group.querySelectorAll<HTMLButtonElement>('button')).filter(
            (item) => !item.disabled && item.getAttribute('aria-disabled') !== 'true'
          );
          const current = items.indexOf(document.activeElement as HTMLButtonElement);
          if (current < 0) return;
          const next =
            event.key === 'Home'
              ? 0
              : event.key === 'End'
              ? items.length - 1
              : (current + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length;
          event.preventDefault();
          event.stopImmediatePropagation();
          items[next]?.focus({ preventScroll: true });
        };
        group.addEventListener('keydown', onKeyDown, true);
        cleanupFocusGroup = () => group.removeEventListener('keydown', onKeyDown, true);
      }
    }

    return () => {
      window.removeEventListener('mousedown', onOutsideMouseDown);
      window.removeEventListener('keydown', onEscapeKey);
      cleanupFocusGroup?.();
    };
  }, [contextMenuTrack]);

  // Global modal Escape key handler (respecting stacking hierarchy)
  useEffect(() => {
    const handleModalEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (showMergeTaxonomyModal) {
          // Native <dialog> handles Esc via onCancel; keep Manage Taxonomy open underneath
          return;
        }
        if (editingTaxonomyItem) {
          e.preventDefault();
          setEditingTaxonomyItem(null);
        } else if (showAddSubgenreModal) {
          e.preventDefault();
          setShowAddSubgenreModal(false);
          setNewSubgenreInput('');
        } else if (showAddGenreModal) {
          e.preventDefault();
          setShowAddGenreModal(false);
          setNewGenreInput('');
        } else if (deleteConfirmItem) {
          e.preventDefault();
          setDeleteConfirmItem(null);
        } else if (deleteTrackModal) {
          e.preventDefault();
          setDeleteTrackModal(null);
        } else if (showBatchLabelModal) {
          e.preventDefault();
          setShowBatchLabelModal(false);
        } else if (showManageTaxonomyModal) {
          e.preventDefault();
          closeManageTaxonomyModal();
        } else if (crateContextMenu) {
          e.preventDefault();
          setCrateContextMenu(null);
        } else if (isTagReviewDrawerOpen) {
          e.preventDefault();
          setIsTagReviewDrawerOpen(false);
        }
      }
    };
    window.addEventListener('keydown', handleModalEscape);
    return () => window.removeEventListener('keydown', handleModalEscape);
  }, [
    showMergeTaxonomyModal,
    editingTaxonomyItem,
    showAddSubgenreModal,
    showAddGenreModal,
    deleteConfirmItem,
    deleteTrackModal,
    showBatchLabelModal,
    showManageTaxonomyModal,
    crateContextMenu,
    isTagReviewDrawerOpen,
  ]);

  // Context menu auto-close and browser default context menu suppression
  useEffect(() => {
    const handleGlobalClick = () => setCrateContextMenu(null);
    const handleContextMenuSuppress = (e: MouseEvent) => {
      if ((e.target as HTMLElement)?.closest('[data-crate-context]')) {
        return; // Allow our custom right-click handler
      }
      e.preventDefault(); // Suppress WebKit "Inspect Element" / "Reload" menu
    };
    window.addEventListener('click', handleGlobalClick);
    window.addEventListener('contextmenu', handleContextMenuSuppress);
    return () => {
      window.removeEventListener('click', handleGlobalClick);
      window.removeEventListener('contextmenu', handleContextMenuSuppress);
    };
  }, []);

  // Monitor Library Table Horizontal Scroll state on resize and data updates
  useEffect(() => {
    const el = libraryTableRef.current;
    if (!el) return;
    const update = () => checkTableScroll(el);
    update();
    window.addEventListener('resize', update);
    const timer = setTimeout(update, 200);
    return () => {
      window.removeEventListener('resize', update);
      clearTimeout(timer);
    };
  }, [tracks, libraryTab]);

  const resolveTaxonomyGenre = (rawGenre: string | null | undefined): string => {
    const firstTaxGenre = Object.keys(genreTaxonomy)[0] || '';
    if (!rawGenre || !rawGenre.trim()) return firstTaxGenre;
    const { genre } = normalizeLegacyGenrePair(rawGenre, '', genreTaxonomy);
    return genreTaxonomy[genre] ? genre : firstTaxGenre;
  };

  const buildAiConfigPayload = () => ({
    provider: aiProvider,
    model: aiModel,
    api_key: aiApiKey,
    base_url: aiBaseUrl,
  });

  const fetchTrackGenreSuggestions = async (track: TrackRecord) => {
    const reqKey = `${track.id}:${track.filepath}:${track.title}`;
    suggestRequestKeyRef.current = reqKey;
    setIsSuggestingGenre(true);
    setTrackSuggestions(null);
    try {
      const res = await callBridge<GenreSuggestResponse>('suggest_genre', {
        track_id: track.id > 0 ? track.id : undefined,
        artist: track.artist,
        title: track.title,
        filepath: track.filepath,
        cloud_id: track.cloud_id,
        bpm: track.bpm,
        musical_key: track.musical_key,
        taxonomy: genreTaxonomy,
        ai_config: buildAiConfigPayload(),
      });
      if (suggestRequestKeyRef.current === reqKey && res?.ok) {
        setTrackSuggestions(res);
      }
    } catch (err) {
      console.warn('Genre suggestion failed', err);
    } finally {
      if (suggestRequestKeyRef.current === reqKey) {
        setIsSuggestingGenre(false);
      }
    }
  };

  const applySuggestedGenreToDrawer = (
    s: GenreSuggestionItem,
    effectiveBpm?: number | null
  ) => {
    setOverrideGenre(s.genre);
    setSelectedParentGenreForSub(s.genre);
    setOverrideSubgenre(s.subgenre);
    if (!overrideBpm && effectiveBpm && effectiveBpm > 0) {
      setOverrideBpm(
        effectiveBpm % 1 === 0 ? effectiveBpm.toString() : effectiveBpm.toFixed(1)
      );
    }
  };

  const handleSuggestStreamingTrack = async (item: StreamingBrowserTrack) => {
    const rowKey = item.cloud_id;
    setSuggestingStreamKey(rowKey);
    try {
      const res = await callBridge<GenreSuggestResponse>('suggest_genre', {
        track_id: item.crateforge_track_id || undefined,
        artist: item.artist,
        title: item.title,
        cloud_id: item.cloud_id,
        bpm: item.bpm || undefined,
        musical_key: item.musical_key || undefined,
        taxonomy: genreTaxonomy,
        ai_config: buildAiConfigPayload(),
      });
      const top = res?.suggestions?.[0];
      if (res?.ok && top) {
        setStreamDraftTags((prev) => ({
          ...prev,
          [rowKey]: { genre: top.genre, subgenre: top.subgenre },
        }));
        const runners = (res.suggestions || [])
          .slice(1, 3)
          .map((s) => `${s.genre}/${s.subgenre}`)
          .join(', ');
        triggerToast(
          `Suggested "${top.genre} / ${top.subgenre}" (${Math.round(top.confidence * 100)}%) — ${top.reason}${runners ? ` · Alt: ${runners}` : ''}`
        );
      }
    } catch (err) {
      triggerToast(`Suggestion error: ${String(err)}`);
    } finally {
      setSuggestingStreamKey((prev) => (prev === rowKey ? null : prev));
    }
  };

  const openTagReviewDrawer = (track: TrackRecord, focusBpm = false) => {
    setSelectedTrack(track);
    const draftKey = track.cloud_id;
    const draft = draftKey && streamDraftTags[draftKey] ? streamDraftTags[draftKey] : null;
    const firstTaxGenre = Object.keys(genreTaxonomy)[0] || '';
    const rawGenre = draft?.genre || track.genre || firstTaxGenre;
    const rawSubgenre = draft?.subgenre || track.subgenre || '';
    const { genre: effectiveGenre, subgenre: effectiveSubgenre } = normalizeLegacyGenrePair(
      rawGenre,
      rawSubgenre,
      genreTaxonomy
    );

    setOverrideGenre(effectiveGenre);
    setOverrideSubgenre(effectiveSubgenre);
    setOverrideBpm(track.bpm ? (track.bpm % 1 === 0 ? track.bpm.toString() : track.bpm.toFixed(1)) : '');
    setTapTimes([]);
    setTapCount(0);
    setIsTagReviewDrawerOpen(true);
    void fetchTrackGenreSuggestions(track);
    if (focusBpm) {
      setTimeout(() => {
        bpmInputRef.current?.focus();
        bpmInputRef.current?.select();
      }, 100);
    }
  };

  const closeTagReviewDrawer = () => {
    suggestRequestKeyRef.current = '';
    setIsTagReviewDrawerOpen(false);
    setSelectedTrack(null);
    setTrackSuggestions(null);
    setIsSuggestingGenre(false);
  };

  const handleTapBpm = () => {
    const now = performance.now();
    setIsTappingFeedback(true);
    setTimeout(() => setIsTappingFeedback(false), 120);

    setTapTimes((prev) => {
      // If idle for more than 2.5s, start a fresh tap sequence
      const filtered = prev.length > 0 && now - prev[prev.length - 1] > 2500 ? [] : prev;
      const updated = [...filtered, now];

      if (updated.length >= 2) {
        // Average the intervals over the last 8 taps
        const windowTaps = updated.slice(-9);
        const intervals: number[] = [];
        for (let i = 1; i < windowTaps.length; i++) {
          intervals.push(windowTaps[i] - windowTaps[i - 1]);
        }
        const avgMs = intervals.reduce((a, b) => a + b, 0) / intervals.length;
        if (avgMs > 0) {
          const rawBpm = 60000 / avgMs;
          const clamped = Math.max(30, Math.min(300, rawBpm));
          setOverrideBpm(clamped.toFixed(1));
        }
      }
      setTapCount(updated.length);
      return updated;
    });
  };

  const handleDoubleBpm = () => {
    const current = parseFloat(overrideBpm);
    if (!isNaN(current) && current > 0) {
      const doubled = Math.min(400, current * 2);
      setOverrideBpm(doubled % 1 === 0 ? doubled.toString() : doubled.toFixed(1));
    }
  };

  const handleHalfBpm = () => {
    const current = parseFloat(overrideBpm);
    if (!isNaN(current) && current > 0) {
      const halved = Math.max(20, current / 2);
      setOverrideBpm(halved % 1 === 0 ? halved.toString() : halved.toFixed(1));
    }
  };

  const handleResetTap = () => {
    setTapTimes([]);
    setTapCount(0);
    if (selectedTrack?.bpm) {
      setOverrideBpm(selectedTrack.bpm % 1 === 0 ? selectedTrack.bpm.toString() : selectedTrack.bpm.toFixed(1));
    } else {
      setOverrideBpm('');
    }
  };


  const handleIngestTrack = async (
    presetOrPayload: Partial<PromoPreset> & {
      filepath?: string;
      file_size?: number;
      file_base64?: string;
    },
    refreshAndToast = true
  ) => {
    setIngestStage(1);
    const stageTimer = window.setInterval(() => {
      setIngestStage((prev) => (prev < 4 ? prev + 1 : prev));
    }, 120);

    try {
      const res = await callBridge<{
        ok: boolean;
        classification: { primary_genre: string; subgenre: string; engine: string };
        routed_path: string;
        primary_m3u8: string;
        subgenre_m3u8: string;
        parent_crate: string;
        subgenre_crate: string;
        track: TrackRecord | null;
      }>('ingest_file', presetOrPayload);

      window.clearInterval(stageTimer);
      setIngestStage(5);

      if (res.ok) {
        setLastIngested({
          routed_path: res.routed_path,
          primary_m3u8: res.primary_m3u8,
          subgenre_m3u8: res.subgenre_m3u8,
          parent_crate: res.parent_crate,
          subgenre_crate: res.subgenre_crate,
          track: res.track,
          engine: res.classification.engine,
        });
        if (refreshAndToast) {
          await refreshDashboard();
          triggerToast(
            `Routed to ${res.classification.primary_genre} %% ${res.classification.subgenre}`
          );
        }
      }
    } catch (err) {
      window.clearInterval(stageTimer);
      setIngestStage(0);
      if (refreshAndToast) {
        triggerToast(`Ingestion error: ${String(err)}`);
      }
      throw err;
    }
  };

  const toBase64 = (f: File): Promise<string> =>
    new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || '');
        const comma = res.indexOf(',');
        resolve(comma >= 0 ? res.slice(comma + 1) : res);
      };
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(f);
    });

  const [batchProgress, setBatchProgress] = useState<{
    current: number;
    total: number;
    filename: string;
  } | null>(null);

  const handleIngestFileBatch = async (filepaths: string[]) => {
    if (!filepaths || filepaths.length === 0) return;
    const total = filepaths.length;
    if (total === 1) {
      await handleIngestTrack({ filepath: filepaths[0] });
      return;
    }

    let successful = 0;
    for (let i = 0; i < total; i++) {
      const fp = filepaths[i];
      const fname = fp.split('/').pop() || fp;
      setBatchProgress({ current: i + 1, total, filename: fname });
      try {
        await handleIngestTrack({ filepath: fp }, false);
        successful++;
      } catch (err) {
        console.error(`Failed to ingest ${fp}`, err);
      }
    }
    setBatchProgress(null);
    await refreshDashboard();
    triggerToast(`Batch Ingestion Complete: ${successful} of ${total} tracks added to Library & Serato!`);
  };

  const handleMultipleFilesDropped = async (files: File[]) => {
    if (!files || files.length === 0) return;
    const total = files.length;
    if (total === 1) {
      await handleRealFileIngest(files[0]);
      return;
    }

    let successful = 0;
    for (let i = 0; i < total; i++) {
      const f = files[i];
      setBatchProgress({ current: i + 1, total, filename: f.name });
      try {
        const nativePath = (f as unknown as { path?: string }).path;
        if (nativePath) {
          await handleIngestTrack({ filepath: nativePath, filename: f.name, file_size: f.size }, false);
        } else {
          const b64 = await toBase64(f);
          await handleIngestTrack({ filename: f.name, file_size: f.size, file_base64: b64 }, false);
        }
        successful++;
      } catch (err) {
        console.error(`Failed to ingest dropped file ${f.name}`, err);
      }
    }
    setBatchProgress(null);
    await refreshDashboard();
    triggerToast(`Batch Ingestion Complete: ${successful} of ${total} tracks added to Library & Serato!`);
  };

  const handleRealFileIngest = async (file: File) => {
    const nativePath = (file as unknown as { path?: string }).path;
    if (nativePath) {
      await handleIngestTrack({ filepath: nativePath, filename: file.name, file_size: file.size });
      return;
    }

    const b64 = await toBase64(file);
    await handleIngestTrack({
      filename: file.name,
      file_size: file.size,
      file_base64: b64,
    });
  };

  const csvInputRef = useRef<HTMLInputElement | null>(null);

  const handleExportSeratoCsv = async () => {
    try {
      const res = await callBridge<{ ok: boolean; filename?: string; csv?: string }>('export_serato_csv');
      if (res.ok && res.csv !== undefined) {
        const blob = new Blob([res.csv], { type: 'text/csv;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = res.filename || 'crateforge_serato_export.csv';
        a.click();
        URL.revokeObjectURL(url);
        triggerToast(`Exported ${res.filename || 'crateforge_serato_export.csv'} with [Primary Genre] - [Subgenre] tags`);
      }
    } catch (err) {
      triggerToast(`CSV export failed: ${String(err)}`);
    }
  };

  const handleImportSeratoCsv = async (file: File) => {
    try {
      const csvText = await file.text();
      const res = await callBridge<{ ok: boolean; imported_count: number; updated_count: number }>(
        'import_serato_csv',
        { csv_text: csvText, sync_serato: false }
      );
      if (res.ok) {
        await refreshDashboard();
        triggerToast(
          `Imported CSV: ${res.imported_count} added, ${res.updated_count} updated & normalized onto taxonomy`
        );
      }
    } catch (err) {
      triggerToast(`CSV import failed: ${String(err)}`);
    }
  };

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const handleChooseAudioFiles = async () => {
    try {
      const res = await callBridge<{ ok: boolean; filepaths?: string[] }>('pick_audio_files');
      if (res && res.ok && Array.isArray(res.filepaths) && res.filepaths.length > 0) {
        await handleIngestFileBatch(res.filepaths);
        return;
      }
    } catch (e) {
      console.warn('Bridge pick_audio_files cancelled or fallback needed', e);
    }
    // Fallback: trigger HTML file input click
    fileInputRef.current?.click();
  };

  const handleCommitOverride = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedTrack) return;
    setIsSavingOverride(true);
    try {
      const parsedBpm = overrideBpm ? parseFloat(overrideBpm) : null;
      const validBpm = parsedBpm && !isNaN(parsedBpm) && parsedBpm > 0 ? parsedBpm : undefined;
      const res = await callBridge<{
        ok: boolean;
        track: TrackRecord;
        parent_crate: string;
        subgenre_crate: string;
      }>('override_classification', {
        track_id: selectedTrack.id,
        filepath: selectedTrack.filepath,
        genre: overrideGenre,
        subgenre: overrideSubgenre,
        bpm: validBpm,
      });
      if (res.ok) {
        handleAddNewSubgenre(overrideGenre, overrideSubgenre);
        const resolvedBpm = res.track?.bpm ?? validBpm ?? selectedTrack.bpm;
        setPlayingTrack((prev) => {
          if (
            prev &&
            (prev.id === selectedTrack.id ||
              prev.filepath === selectedTrack.filepath ||
              (prev.cloud_id && selectedTrack.cloud_id && prev.cloud_id === selectedTrack.cloud_id))
          ) {
            return {
              ...prev,
              id: res.track?.id ?? prev.id,
              filepath: res.track?.filepath || prev.filepath,
              genre: overrideGenre,
              subgenre: overrideSubgenre,
              bpm: resolvedBpm,
              textual_summary: `${prev.artist} - ${prev.title} (${overrideGenre} / ${overrideSubgenre})`,
            };
          }
          return prev;
        });

        if (selectedTrack.cloud_id) {
          setStreamDraftTags((prev) => ({
            ...prev,
            [selectedTrack.cloud_id!]: { genre: overrideGenre, subgenre: overrideSubgenre },
          }));
        }

        if (activeView === 'streaming') {
          await loadStreamingBrowser(
            streamProvider,
            selectedStreamPlaylistId,
            streamSearchQuery,
            streamGenreFilter,
            streamStatusFilter,
            true
          );
        }

        await refreshDashboard();
        closeTagReviewDrawer();
        const bpmNotice = resolvedBpm ? ` [${resolvedBpm.toFixed(1)} BPM]` : '';
        triggerToast(
          `Saved Serato Tag "${overrideGenre} - ${overrideSubgenre}"${bpmNotice} for "${selectedTrack.title}" & synced Serato`
        );
      }
    } catch (err) {
      triggerToast(`Override error: ${String(err)}`);
    } finally {
      setIsSavingOverride(false);
    }
  };

  const handleResetTrackToQueue = async (track: TrackRecord) => {
    try {
      const res = await callBridge<{ ok: boolean }>('reset_track_tags', { track_id: track.id });
      if (res.ok) {
        await refreshDashboard();
        triggerToast(`Moved "${track.title}" back to Queue for re-tagging`);
      }
    } catch (err) {
      triggerToast(`Error moving to queue: ${String(err)}`);
    }
  };

  const openBatchLabelModal = (target: 'library' | 'streaming' = 'library') => {
    setBatchLabelTarget(target);
    const firstTaxGenre = Object.keys(genreTaxonomy)[0] || '';
    if (target === 'streaming') {
      const firstStream = streamBrowserTracks.find((t) => selectedStreamKeys[t.cloud_id]);
      const rawDraft = firstStream ? streamDraftTags[firstStream.cloud_id] : undefined;
      const { genre: initialGenre, subgenre: initialSubgenre } = normalizeLegacyGenrePair(
        (rawDraft?.genre && rawDraft.genre.trim()) || firstStream?.proposed_genre || firstTaxGenre,
        (rawDraft?.subgenre && rawDraft.subgenre.trim()) || firstStream?.proposed_subgenre || '',
        genreTaxonomy
      );
      setBatchGenre(initialGenre);
      setBatchSubgenre(initialSubgenre);
      setShowBatchLabelModal(true);
      return;
    }

    const firstSelectedTrack = tracks.find((t) => selectedLibraryIds[t.id]);
    const { genre: initialGenre, subgenre: initialSubgenre } = normalizeLegacyGenrePair(
      (firstSelectedTrack?.genre && firstSelectedTrack.genre.trim()) || firstTaxGenre,
      (firstSelectedTrack?.subgenre && firstSelectedTrack.subgenre.trim()) || '',
      genreTaxonomy
    );

    setBatchGenre(initialGenre);
    setBatchSubgenre(initialSubgenre);
    setShowBatchLabelModal(true);
  };

  const handleConfirmBatchLabel = async () => {
    if (batchLabelTarget === 'streaming') {
      const checkedItems = streamBrowserTracks.filter((t) => selectedStreamKeys[t.cloud_id]);
      if (checkedItems.length === 0) return;

      setIsApplyingBatchLabel(true);
      try {
        const payloadTracks = checkedItems.map((item) => ({
          ...buildStreamingPayloadItem(item),
          genre: batchGenre,
          subgenre: batchSubgenre,
        }));
        const res = await callBridge<{
          ok: boolean;
          ingested_count: number;
        }>('ingest_streaming_selection', {
          tracks: payloadTracks,
        });
        if (res.ok) {
          handleAddNewSubgenre(batchGenre, batchSubgenre);
          setStreamDraftTags((prev) => {
            const next = { ...prev };
            checkedItems.forEach((it) => {
              next[it.cloud_id] = { genre: batchGenre, subgenre: batchSubgenre };
            });
            return next;
          });
          setSelectedStreamKeys({});
          setShowBatchLabelModal(false);
          await loadStreamingBrowser(
            streamProvider,
            selectedStreamPlaylistId,
            streamSearchQuery,
            streamGenreFilter,
            streamStatusFilter,
            true
          );
          await refreshDashboard();
          triggerToast(
            `Labeled ${res.ingested_count || checkedItems.length} streaming tracks as "${batchGenre} / ${batchSubgenre}" & updated Serato crates!`
          );
        }
      } catch (err) {
        triggerToast(`Streaming batch labeling error: ${String(err)}`);
      } finally {
        setIsApplyingBatchLabel(false);
      }
      return;
    }

    const selectedIds = Object.keys(selectedLibraryIds)
      .map(Number)
      .filter((id) => selectedLibraryIds[id]);
    if (selectedIds.length === 0) return;

    setIsApplyingBatchLabel(true);
    try {
      const res = await callBridge<{
        ok: boolean;
        updated_count: number;
        genre: string;
        subgenre: string;
      }>('batch_override_classification', {
        track_ids: selectedIds,
        genre: batchGenre,
        subgenre: batchSubgenre,
      });

      if (res.ok) {
        handleAddNewSubgenre(batchGenre, batchSubgenre);
        setSelectedLibraryIds({});
        setShowBatchLabelModal(false);
        await refreshDashboard();
        triggerToast(
          `Successfully labeled ${res.updated_count || selectedIds.length} tracks as "${batchGenre} / ${batchSubgenre}" & updated Serato crates!`
        );
      }
    } catch (err) {
      triggerToast(`Batch labeling error: ${String(err)}`);
    } finally {
      setIsApplyingBatchLabel(false);
    }
  };

  const handleOpenBatchSmartSuggest = async (target: 'library' | 'streaming' = 'library') => {
    const selectedTracks: TrackRecord[] =
      target === 'streaming'
        ? streamBrowserTracks
            .filter((st) => selectedStreamKeys[st.cloud_id])
            .map((st) => ({
              id: st.crateforge_track_id || -(Math.abs(st.asset_id) || 1),
              filepath: st.portable_id,
              title: st.title,
              artist: st.artist,
              bpm: st.bpm,
              musical_key: st.musical_key,
              camelot_code: st.camelot_code || null,
              genre: streamDraftTags[st.cloud_id]?.genre || st.proposed_genre || '',
              subgenre: streamDraftTags[st.cloud_id]?.subgenre || st.proposed_subgenre || '',
              source_type: 'streaming' as const,
              cloud_id: st.cloud_id,
              energy_score: 0.72,
              textual_summary: `${st.artist} - ${st.title}`,
              created_at: new Date().toISOString(),
            }))
        : tracks.filter((t) => selectedLibraryIds[t.id]);
    if (selectedTracks.length === 0) return;

    setShowSmartSuggestModal(true);
    setIsRunningBatchSuggest(true);
    setBatchSuggestItems([]);
    try {
      const res = await callBridge<{ ok: boolean; results: GenreSuggestResponse[] }>(
        'batch_suggest_genre',
        {
          tracks: selectedTracks.map((t) => ({
            track_id: t.id > 0 ? t.id : undefined,
            artist: t.artist,
            title: t.title,
            filepath: t.filepath,
            cloud_id: t.cloud_id,
            bpm: t.bpm,
            musical_key: t.musical_key,
          })),
          taxonomy: genreTaxonomy,
          ai_config: buildAiConfigPayload(),
        }
      );
      if (res.ok && Array.isArray(res.results)) {
        const mapped = selectedTracks.map((tr, i) => {
          const resp = res.results[i];
          return {
            track: tr,
            response: resp,
            selectedIdx: 0,
            approved: Boolean(resp?.suggestions?.length),
          };
        });
        setBatchSuggestItems(mapped);
      }
    } catch (err) {
      triggerToast(`Smart suggest error: ${String(err)}`);
      setShowSmartSuggestModal(false);
    } finally {
      setIsRunningBatchSuggest(false);
    }
  };

  const handleApplyBatchSuggestions = async () => {
    const approvedItems = batchSuggestItems.filter(
      (item) => item.approved && item.response?.suggestions?.[item.selectedIdx]
    );
    if (approvedItems.length === 0) return;

    setIsApplyingBatchSuggestions(true);
    let updatedCount = 0;
    try {
      const unimportedStreamingPayloads: Array<ReturnType<typeof buildStreamingPayloadItem>> = [];
      for (const item of approvedItems) {
        const chosen = item.response.suggestions[item.selectedIdx];
        handleAddNewSubgenre(chosen.genre, chosen.subgenre);
        const matchStream =
          item.track.source_type === 'streaming'
            ? streamBrowserTracks.find(
                (st) => st.cloud_id === item.track.cloud_id || st.portable_id === item.track.filepath
              )
            : undefined;
        if (matchStream && item.track.id <= 0) {
          unimportedStreamingPayloads.push({
            ...buildStreamingPayloadItem(matchStream),
            genre: chosen.genre,
            subgenre: chosen.subgenre,
          });
        } else {
          const res = await callBridge<{ ok: boolean }>('override_classification', {
            track_id: item.track.id,
            filepath: item.track.filepath,
            genre: chosen.genre,
            subgenre: chosen.subgenre,
            bpm: item.track.bpm || item.response.effective_bpm || undefined,
          });
          if (res.ok) updatedCount++;
        }
      }
      if (unimportedStreamingPayloads.length > 0) {
        const sres = await callBridge<{ ok: boolean; ingested_count: number }>(
          'ingest_streaming_selection',
          { tracks: unimportedStreamingPayloads }
        );
        if (sres.ok) {
          updatedCount += sres.ingested_count || unimportedStreamingPayloads.length;
        }
      }
      setSelectedLibraryIds({});
      setSelectedStreamKeys({});
      setShowSmartSuggestModal(false);
      if (activeView === 'streaming') {
        await loadStreamingBrowser(
          streamProvider,
          selectedStreamPlaylistId,
          streamSearchQuery,
          streamGenreFilter,
          streamStatusFilter,
          true
        );
      }
      await refreshDashboard();
      triggerToast(
        `Applied track-specific suggestions to ${updatedCount} track${updatedCount === 1 ? '' : 's'} & updated Serato crates!`
      );
    } catch (err) {
      triggerToast(`Error applying suggestions: ${String(err)}`);
    } finally {
      setIsApplyingBatchSuggestions(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTrackModal) return;
    setIsDeletingTracks(true);
    try {
      if (deleteTrackModal.type === 'single' && deleteTrackModal.track) {
        await callBridge('delete_tracks', { track_ids: [deleteTrackModal.track.id] });
        triggerToast(`Removed "${deleteTrackModal.track.title}" from library`);
        setSelectedLibraryIds((prev) => {
          const next = { ...prev };
          delete next[deleteTrackModal.track!.id];
          return next;
        });
      } else if (deleteTrackModal.type === 'batch' && deleteTrackModal.ids) {
        const res = await callBridge<{ ok: boolean; removed_count: number }>('delete_tracks', {
          track_ids: deleteTrackModal.ids,
        });
        triggerToast(`Removed ${res.removed_count ?? deleteTrackModal.count} tracks from library`);
        setSelectedLibraryIds({});
      } else if (deleteTrackModal.type === 'all') {
        const res = await callBridge<{ ok: boolean; removed_count: number }>('delete_tracks', {
          delete_all: true,
        });
        triggerToast(`Cleared all ${res.removed_count ?? 0} tracks from library`);
        setSelectedLibraryIds({});
      }
      setDeleteTrackModal(null);
      await refreshDashboard();
    } catch (err) {
      triggerToast(`Error removing tracks: ${String(err)}`);
    } finally {
      setIsDeletingTracks(false);
    }
  };

  const handleSynthesizeCrate = async (exportToSerato: boolean) => {
    setIsSynthesizing(true);
    localStorage.setItem('crateforge_ai_provider', aiProvider);
    localStorage.setItem('crateforge_ai_model', aiModel);
    localStorage.setItem('crateforge_ai_key', aiApiKey);
    localStorage.setItem('crateforge_ai_baseurl', aiBaseUrl);
    try {
      const res = await callBridge<{ ok: boolean; result: SynthesizedCrateResult }>(
        'conversational_crate',
        {
          prompt: nlPrompt,
          crate_name: customCrateName || undefined,
          export_to_serato: exportToSerato,
          max_tracks: 12,
          ai_provider: aiProvider,
          ai_model: aiModel,
          api_key: aiApiKey || undefined,
          base_url: aiBaseUrl || undefined,
        }
      );
      if (res.ok) {
        setSynthResult(res.result);
        await refreshDashboard();
        if (exportToSerato && res.result.crate_path) {
          const fname = res.result.crate_path.split('/').pop() || null;
          if (fname) setSelectedCrateInspector(fname);
          triggerToast(`Exported Serato crate: ${fname}`);
        }
      }
    } catch (err) {
      triggerToast(`Crate synthesis error: ${String(err)}`);
    } finally {
      setIsSynthesizing(false);
    }
  };

  const loadStreamingBrowser = async (
    providerOverride?: 'tidal' | 'apple_music' | 'beatport' | 'beatsource' | 'soundcloud',
    playlistIdOverride?: number | null,
    searchOverride?: string,
    genreOverride?: string,
    statusOverride?: 'all' | 'labeled' | 'unlabeled',
    preservePage = false
  ) => {
    const prov = providerOverride ?? streamProvider;
    const cid =
      playlistIdOverride !== undefined ? playlistIdOverride : selectedStreamPlaylistId;
    const sq = searchOverride !== undefined ? searchOverride : streamSearchQuery;
    const gf = genreOverride !== undefined ? genreOverride : streamGenreFilter;
    const sf = statusOverride !== undefined ? statusOverride : streamStatusFilter;

    setIsLoadingStreamBrowser(true);
    try {
      const res = await callBridge<{
        ok: boolean;
        provider: 'tidal' | 'apple_music' | 'beatport' | 'beatsource' | 'soundcloud';
        services: StreamingServiceInfo[];
        playlists: StreamingPlaylistInfo[];
        tracks: StreamingBrowserTrack[];
      }>('streaming_browser_state', {
        provider: prov,
        container_id: cid,
        search_query: sq,
        genre_filter: gf === 'all' ? undefined : gf,
        status_filter: sf,
        limit: 15000,
      });
      if (res.ok) {
        const nextTracks = res.tracks || [];
        setStreamServices(res.services || []);
        setStreamPlaylists(res.playlists || []);
        setStreamBrowserTracks(nextTracks);
        if (!preservePage) {
          setStreamPage(1);
        } else {
          const maxPages = Math.max(1, Math.ceil(nextTracks.length / streamPageSize));
          setStreamPage((p) => Math.min(p, maxPages));
        }
        setSelectedStreamKeys({});
      }
    } catch (err) {
      triggerToast(`Streaming browser error: ${String(err)}`);
    } finally {
      setIsLoadingStreamBrowser(false);
    }
  };

  useEffect(() => {
    if (activeView === 'streaming') {
      void loadStreamingBrowser();
    }
  }, [activeView]);

  const buildStreamingPayloadItem = (item: StreamingBrowserTrack) => {
    const draftKey = item.cloud_id;
    const draft = streamDraftTags[draftKey] || {
      genre: item.proposed_genre,
      subgenre: item.proposed_subgenre,
    };
    return {
      asset_id: item.asset_id,
      provider: item.provider,
      track_id: item.track_id,
      cloud_id: item.cloud_id,
      title: item.title,
      artist: item.artist,
      bpm: item.bpm || 124.0,
      musical_key: item.musical_key || '4A',
      genre: draft.genre,
      subgenre: draft.subgenre,
    };
  };

  const handleTagSingleStreamingTrack = async (item: StreamingBrowserTrack) => {
    setIsSyncingStreaming(true);
    try {
      const payloadItem = buildStreamingPayloadItem(item);
      const res = await callBridge<{
        ok: boolean;
        ingested_count: number;
      }>('ingest_streaming_selection', {
        tracks: [payloadItem],
      });
      if (res.ok) {
        handleAddNewSubgenre(payloadItem.genre, payloadItem.subgenre);
        setStreamDraftTags((prev) => ({
          ...prev,
          [item.cloud_id]: { genre: payloadItem.genre, subgenre: payloadItem.subgenre },
        }));

        setPlayingTrack((prev) => {
          if (
            prev &&
            (prev.filepath === item.portable_id || prev.cloud_id === item.cloud_id)
          ) {
            return {
              ...prev,
              genre: payloadItem.genre,
              subgenre: payloadItem.subgenre,
              textual_summary: `${prev.artist} - ${prev.title} (${payloadItem.genre} / ${payloadItem.subgenre})`,
            };
          }
          return prev;
        });

        await loadStreamingBrowser(
          streamProvider,
          selectedStreamPlaylistId,
          streamSearchQuery,
          streamGenreFilter,
          streamStatusFilter,
          true
        );
        await refreshDashboard();
        triggerToast(
          `Saved Serato Tag "${payloadItem.genre} / ${payloadItem.subgenre}" for "${item.title}" & updated Serato Crates`
        );
      }
    } catch (err) {
      triggerToast(`Failed to tag streaming track: ${String(err)}`);
    } finally {
      setIsSyncingStreaming(false);
    }
  };

  const totalStreamTracks = streamBrowserTracks.length;
  const totalStreamPages = Math.max(1, Math.ceil(totalStreamTracks / streamPageSize));
  const paginatedStreamTracks = useMemo(() => {
    if (streamPageSize >= totalStreamTracks) return streamBrowserTracks;
    const start = (streamPage - 1) * streamPageSize;
    return streamBrowserTracks.slice(start, start + streamPageSize);
  }, [streamBrowserTracks, streamPage, streamPageSize, totalStreamTracks]);

  const streamSelectedCount = useMemo(() => {
    return Object.values(selectedStreamKeys).filter(Boolean).length;
  }, [selectedStreamKeys]);

  const handleBatchTagStreamingTracks = async () => {
    const checkedItems = streamBrowserTracks.filter((t) => selectedStreamKeys[t.cloud_id]);
    const targetItems =
      checkedItems.length > 0 ? checkedItems : paginatedStreamTracks;
    if (targetItems.length === 0) {
      triggerToast('No streaming tracks found in current selection.');
      return;
    }

    setIsSyncingStreaming(true);
    try {
      const payloadTracks = targetItems.map(buildStreamingPayloadItem);
      const res = await callBridge<{
        ok: boolean;
        ingested_count: number;
      }>('ingest_streaming_selection', {
        tracks: payloadTracks,
      });
      if (res.ok) {
        setStreamDraftTags((prev) => {
          const next = { ...prev };
          payloadTracks.forEach((pt) => {
            handleAddNewSubgenre(pt.genre, pt.subgenre);
            const key = pt.cloud_id.includes(':') ? pt.cloud_id : `${pt.provider}:${pt.cloud_id}`;
            next[key] = { genre: pt.genre, subgenre: pt.subgenre };
          });
          return next;
        });

        setPlayingTrack((prev) => {
          if (!prev) return prev;
          const match = payloadTracks.find(
            (pt) =>
              pt.cloud_id === prev.cloud_id ||
              `streaming://${pt.provider}/${pt.track_id}` === prev.filepath ||
              pt.cloud_id === `tidal:${prev.id}`
          );
          if (match) {
            return {
              ...prev,
              genre: match.genre,
              subgenre: match.subgenre,
              textual_summary: `${prev.artist} - ${prev.title} (${match.genre} / ${match.subgenre})`,
            };
          }
          return prev;
        });

        setSelectedStreamKeys({});
        await loadStreamingBrowser(
          streamProvider,
          selectedStreamPlaylistId,
          streamSearchQuery,
          streamGenreFilter,
          streamStatusFilter,
          true
        );
        await refreshDashboard();
        triggerToast(
          `Updated Genre / Sub-Genre in Serato & Crates for ${res.ingested_count} ${streamProvider.toUpperCase()} tracks`
        );
      }
    } catch (err) {
      triggerToast(`Streaming sync error: ${String(err)}`);
    } finally {
      setIsSyncingStreaming(false);
    }
  };

  const queueTracks = useMemo(() => {
    return tracks.filter((t) => !t.genre?.trim() || !t.subgenre?.trim());
  }, [tracks]);

  const doneTracks = useMemo(() => {
    return tracks.filter((t) => Boolean(t.genre?.trim() && t.subgenre?.trim()));
  }, [tracks]);

  const filteredTracks = useMemo(() => {
    return tracks.filter((t) => {
      const isDone = Boolean(t.genre?.trim() && t.subgenre?.trim());
      if (libraryTab === 'queue' && isDone) return false;
      if (libraryTab === 'done' && !isDone) return false;

      if (sourceFilter !== 'all' && t.source_type !== sourceFilter) return false;
      if (genreFilter !== 'ALL' && t.genre.toLowerCase() !== genreFilter.toLowerCase()) return false;
      if (camelotFilter && t.camelot_code !== camelotFilter) return false;
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        const hay = `${t.artist} ${t.title} ${t.genre} ${t.subgenre} ${t.camelot_code || ''} ${
          t.cloud_id || ''
        }`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [tracks, libraryTab, sourceFilter, genreFilter, camelotFilter, searchQuery]);

  const selectedLibraryCount = useMemo(() => {
    return Object.values(selectedLibraryIds).filter(Boolean).length;
  }, [selectedLibraryIds]);

  const isAllFilteredSelected = useMemo(() => {
    if (filteredTracks.length === 0) return false;
    return filteredTracks.every((t) => selectedLibraryIds[t.id]);
  }, [filteredTracks, selectedLibraryIds]);

  const isAllStreamPageSelected = useMemo(() => {
    if (paginatedStreamTracks.length === 0) return false;
    return paginatedStreamTracks.every((t) => selectedStreamKeys[t.cloud_id]);
  }, [paginatedStreamTracks, selectedStreamKeys]);

  const activeInspectedCrate = useMemo(() => {
    if (!seratoCrates.length) return null;
    return (
      seratoCrates.find((c) => c.filename === selectedCrateInspector) ||
      seratoCrates.find((c) => c.filename.startsWith('CrateForge')) ||
      seratoCrates[0]
    );
  }, [seratoCrates, selectedCrateInspector]);

  const uniqueGenres = useMemo(() => {
    const set = new Set<string>(Object.keys(genreTaxonomy));
    tracks.forEach((t) => {
      if (t.genre?.trim()) set.add(t.genre.trim());
    });
    return ['ALL', ...sortSubs(Array.from(set))];
  }, [tracks, genreTaxonomy]);

  const crateTree = useMemo(() => {
    const groups = new Map<
      string,
      {
        parentName: string;
        parentCrate: SeratoCrateInfo | null;
        subcrates: SeratoCrateInfo[];
      }
    >();

    for (const c of seratoCrates) {
      const pName = c.parent_crate || c.filename.replace(/\.crate$/, '');
      if (!groups.has(pName)) {
        groups.set(pName, { parentName: pName, parentCrate: null, subcrates: [] });
      }
      const entry = groups.get(pName)!;
      if (c.is_nested && c.subcrate) {
        entry.subcrates.push(c);
      } else {
        entry.parentCrate = c;
      }
    }

    return Array.from(groups.values())
      .map((g) => ({
        ...g,
        subcrates: [...g.subcrates].sort((a, b) =>
          (a.subcrate || a.filename).localeCompare(b.subcrate || b.filename, undefined, {
            sensitivity: 'base',
            numeric: true,
          })
        ),
      }))
      .sort((a, b) =>
        a.parentName.localeCompare(b.parentName, undefined, {
          sensitivity: 'base',
          numeric: true,
        })
      );
  }, [seratoCrates]);

  const toggleParentCrateCollapse = (parentName: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setCollapsedParents((prev) => ({
      ...prev,
      [parentName]: !prev[parentName],
    }));
  };

  const inspectedCrateTracks = useMemo<TrackRecord[]>(() => {
    if (!activeInspectedCrate) return [];
    const parts = activeInspectedCrate.filename.replace(/\.crate$/, '').split('%%');
    return activeInspectedCrate.tracks.map((tPath, idx) => {
      const cleanPath = tPath.startsWith('/') ? tPath.slice(1) : tPath;
      const fullPath = tPath.startsWith('/') ? tPath : `/${tPath}`;
      const found = tracks.find((tr) => {
        if (
          tr.filepath === fullPath ||
          tr.filepath === tPath ||
          (cleanPath && tr.filepath.endsWith(cleanPath))
        ) {
          return true;
        }
        if (tr.source_type === 'streaming') {
          if (tr.cloud_id && tPath.includes(tr.cloud_id)) return true;
          if (tr.filepath && (tPath.includes(tr.filepath) || tr.filepath.includes(tPath))) {
            return true;
          }
        }
        return false;
      });
      if (found) return found;

      const isStream = tPath.includes('://');
      const filename = tPath.split('/').pop() || tPath;
      const cleanName = filename.replace(/\.[^/.]+$/, '');
      let fallbackArtist = 'Unknown Artist';
      let fallbackTitle = cleanName;
      if (cleanName.includes(' - ')) {
        const splitParts = cleanName.split(' - ');
        fallbackArtist = splitParts[0].trim();
        fallbackTitle = splitParts.slice(1).join(' - ').trim();
      }
      return {
        id: -(idx + 1000),
        title: fallbackTitle,
        artist: fallbackArtist,
        genre: parts[0] || 'General',
        subgenre: parts[1] || 'General',
        bpm: null,
        camelot_code: null,
        musical_key: null,
        energy_score: 0.5,
        source_type: (isStream ? 'streaming' : 'local') as 'local' | 'streaming',
        filepath: tPath,
        cloud_id: isStream ? tPath.split('/').pop() || null : null,
        textual_summary: `${fallbackArtist} - ${fallbackTitle}`,
        created_at: new Date().toISOString(),
      };
    });
  }, [activeInspectedCrate, tracks]);

  const activeQueueForTransport = useMemo<TrackRecord[]>(() => {
    if (activeView === 'crate_detail' && inspectedCrateTracks.length > 0) {
      return inspectedCrateTracks;
    }
    if (activeView === 'streaming' && paginatedStreamTracks.length > 0) {
      return paginatedStreamTracks.map((item) => streamingTrackToRecord(item));
    }
    if (activeView === 'synthesizer' && synthResult?.tracks.length) {
      return synthResult.tracks.map((item) => item.track);
    }
    return filteredTracks.length > 0 ? filteredTracks : tracks;
  }, [
    activeView,
    inspectedCrateTracks,
    paginatedStreamTracks,
    synthResult,
    filteredTracks,
    tracks,
    streamDraftTags,
  ]);

  const sameTrack = (a: TrackRecord | null | undefined, t: TrackRecord) =>
    Boolean(
      a &&
        ((a.filepath && t.filepath && a.filepath === t.filepath) ||
          (a.cloud_id && t.cloud_id && a.cloud_id === t.cloud_id) ||
          (a.id > 0 && t.id > 0 && a.id === t.id) ||
          (a.source_type === t.source_type &&
            a.title &&
            t.title &&
            a.artist &&
            t.artist &&
            a.title.toLowerCase() === t.title.toLowerCase() &&
            a.artist.toLowerCase() === t.artist.toLowerCase()))
    );

  const isTrackCurrentlyLoaded = (t: TrackRecord) => sameTrack(playingTrack, t);

  // Remembers the queue & index the current track was last playing within, so Next
  // never falls back to the first song when the visible list changes or filters out the track.
  const playbackQueueRef = useRef<TrackRecord[]>([]);
  const playbackIndexRef = useRef<number>(-1);

  useEffect(() => {
    if (!playingTrack) return;
    const idx = activeQueueForTransport.findIndex((t) => sameTrack(playingTrack, t));
    if (idx >= 0) {
      playbackQueueRef.current = activeQueueForTransport;
      playbackIndexRef.current = idx;
    }
  }, [playingTrack, activeQueueForTransport]);

  const handleHeroPlay = (list: TrackRecord[]) => {
    if (list.length === 0) return;
    if (playingTrack && list.some((t) => isTrackCurrentlyLoaded(t))) {
      togglePlayTrack(playingTrack);
      return;
    }
    togglePlayTrack(list[0]);
  };

  const handleShufflePlay = (list: TrackRecord[]) => {
    if (list.length === 0) return;
    setShuffleMode(true);
    const candidates =
      list.length > 1 && playingTrack ? list.filter((t) => !isTrackCurrentlyLoaded(t)) : list;
    const pick = candidates[Math.floor(Math.random() * candidates.length)] || list[0];
    togglePlayTrack(pick);
  };

  const handlePlayNext = (fromEnded = false) => {
    const list = activeQueueForTransport;
    const idx = playingTrack ? list.findIndex((t) => isTrackCurrentlyLoaded(t)) : -1;

    if (idx >= 0) {
      if (shuffleMode && list.length > 1) {
        const candidates = list.filter((t) => !isTrackCurrentlyLoaded(t));
        const pick = candidates[Math.floor(Math.random() * candidates.length)] || list[0];
        togglePlayTrack(pick);
        return;
      }
      const nextIdx = (idx + 1) % list.length;
      if (fromEnded && nextIdx === 0 && !repeatMode) {
        setIsPlaying(false);
        return;
      }
      togglePlayTrack(list[nextIdx]);
      return;
    }

    const prevQueue = playbackQueueRef.current;
    const foundPrevIdx = playingTrack
      ? prevQueue.findIndex((t) => sameTrack(playingTrack, t))
      : -1;
    const oldIdx = foundPrevIdx >= 0 ? foundPrevIdx : playbackIndexRef.current;

    if (oldIdx >= 0 && prevQueue.length > 0) {
      if (shuffleMode) {
        const pool = list.length > 0 ? list : prevQueue;
        const candidates = pool.length > 1 ? pool.filter((t) => !isTrackCurrentlyLoaded(t)) : pool;
        const pick = candidates[Math.floor(Math.random() * candidates.length)] || pool[0];
        if (pick) togglePlayTrack(pick);
        return;
      }
      let nextTarget: TrackRecord | null = null;
      let wrappedPastEnd = false;
      for (let offset = 1; offset < prevQueue.length; offset++) {
        const rawIdx = oldIdx + offset;
        if (rawIdx >= prevQueue.length) wrappedPastEnd = true;
        const cand = prevQueue[rawIdx % prevQueue.length];
        const liveMatch = list.find((t) => sameTrack(t, cand));
        if (liveMatch) {
          nextTarget = liveMatch;
          break;
        }
      }
      if (nextTarget) {
        if (fromEnded && wrappedPastEnd && !repeatMode) {
          setIsPlaying(false);
          return;
        }
        togglePlayTrack(nextTarget);
        return;
      }
      const fallbackNextIdx = (oldIdx + 1) % prevQueue.length;
      if (fromEnded && fallbackNextIdx === 0 && !repeatMode) {
        setIsPlaying(false);
        return;
      }
      togglePlayTrack(prevQueue[fallbackNextIdx]);
      return;
    }

    if (list.length === 0) {
      if (fromEnded) setIsPlaying(false);
      return;
    }
    togglePlayTrack(list[0]);
  };

  const handlePlayPrevious = () => {
    const audio = audioRef.current;
    if (audio && audio.currentTime > 3) {
      seekAudio(0);
      return;
    }
    const list = activeQueueForTransport;
    const idx = playingTrack ? list.findIndex((t) => isTrackCurrentlyLoaded(t)) : -1;

    if (idx >= 0) {
      const prevIdx = (idx - 1 + list.length) % list.length;
      togglePlayTrack(list[prevIdx]);
      return;
    }

    const prevQueue = playbackQueueRef.current;
    const foundPrevIdx = playingTrack
      ? prevQueue.findIndex((t) => sameTrack(playingTrack, t))
      : -1;
    const oldIdx = foundPrevIdx >= 0 ? foundPrevIdx : playbackIndexRef.current;

    if (oldIdx >= 0 && prevQueue.length > 0) {
      for (let offset = 1; offset < prevQueue.length; offset++) {
        const cand = prevQueue[(oldIdx - offset + prevQueue.length) % prevQueue.length];
        const liveMatch = list.find((t) => sameTrack(t, cand));
        if (liveMatch) {
          togglePlayTrack(liveMatch);
          return;
        }
      }
      const fallbackPrevIdx = (oldIdx - 1 + prevQueue.length) % prevQueue.length;
      togglePlayTrack(prevQueue[fallbackPrevIdx]);
      return;
    }

    if (list.length === 0) return;
    togglePlayTrack(list[0]);
  };

  const dockTrack = playingTrack || filteredTracks[0] || tracks[0] || null;
  const activeSourceLabel =
    activeView === 'crate_detail' && activeInspectedCrate
      ? activeInspectedCrate.filename.replace(/\.crate$/, '').replace('%%', ' / ')
      : activeView === 'streaming'
      ? `${streamServices.find((s) => s.provider === streamProvider)?.label || streamProvider.toUpperCase()} Sync`
      : activeView === 'synthesizer'
      ? 'AI Set Builder'
      : activeView === 'vetter'
      ? 'Audio Vetter'
      : `Library · ${libraryTab === 'queue' ? 'Queue' : libraryTab === 'done' ? 'Done' : 'All'}`;

  return (
    <div className="min-h-screen flex bg-[#050506] text-white">
      {/* Left Navigation & All Crates Sidebar (Brilliant Design System) */}
      <aside
        className={`sticky top-0 h-screen overflow-hidden ${
          sidebarCollapsed ? 'w-16' : 'w-[248px]'
        } shrink-0 bg-[#0a0a0c] border-r border-white/[0.06] flex flex-col justify-between select-none transition-[width] duration-200 pb-20`}
      >
        {/* Pinned Brand Header — aligns seamlessly with main sticky top bar (63px) */}
        <div
          className={`h-[63px] shrink-0 border-b border-white/[0.06] flex items-center ${
            sidebarCollapsed ? 'justify-center px-2' : 'justify-between gap-2 px-3.5'
          }`}
        >
          <button
            type="button"
            onClick={() => (sidebarCollapsed ? setSidebarCollapsed(false) : setActiveView('library'))}
            title={sidebarCollapsed ? 'Expand CrateForge sidebar' : 'CrateForge Library'}
            className={
              sidebarCollapsed
                ? 'w-8 h-8 rounded-[6px] flex items-center justify-center hover:bg-white/[0.06] transition-colors shrink-0'
                : 'flex items-center text-left rounded-[4px] hover:opacity-85 transition-opacity shrink-0'
            }
          >
            {sidebarCollapsed ? (
              <img
                src={crateforgeMark}
                alt="CrateForge"
                width={256}
                height={256}
                draggable={false}
                className="w-[22px] h-[22px] object-contain select-none pointer-events-none"
              />
            ) : (
              <img
                src={crateforgeLogo}
                alt="CrateForge"
                width={940}
                height={345}
                draggable={false}
                className="h-[40px] w-auto block select-none pointer-events-none"
              />
            )}
          </button>
          {!sidebarCollapsed && (
            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                onClick={refreshDashboard}
                className="p-1.5 rounded-[4px] text-white/30 hover:text-white hover:bg-white/[0.05] transition-colors"
                aria-label="Refresh library"
                title="Refresh library"
              >
                <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={() => setSidebarCollapsed((c) => !c)}
                className="p-1.5 rounded-[4px] text-white/30 hover:text-white hover:bg-white/[0.05] transition-colors"
                aria-label="Collapse left sidebar"
                title="Collapse left sidebar for wider track view"
              >
                <PanelLeftClose className="w-4 h-4" aria-hidden="true" />
              </button>
            </div>
          )}
        </div>

        <div
          className={`${
            sidebarCollapsed ? 'px-2.5 py-3' : 'px-3 py-3.5'
          } flex-1 min-h-0 flex flex-col gap-1 overflow-y-auto`}
        >
          {sidebarCollapsed && (
            <div className="mb-1.5 flex justify-center">
              <button
                type="button"
                onClick={() => setSidebarCollapsed(false)}
                className="p-1.5 rounded-[4px] text-white/30 hover:text-white hover:bg-white/[0.05] transition-colors"
                aria-label="Expand left sidebar"
                title="Expand left sidebar for wider track view"
              >
                <PanelLeftOpen className="w-4 h-4 text-[#3FE0F0]" aria-hidden="true" />
              </button>
            </div>
          )}

          {/* Primary Workspace Navigation */}
          <nav aria-label="Primary navigation" className="space-y-1">
            {(
              [
                { id: 'library', label: 'Library', icon: Library, count: stats.total_tracks },
                { id: 'synthesizer', label: 'AI Set Builder', icon: Sparkles, count: synthResult?.tracks.length || 6 },
                { id: 'ingest', label: 'Ingest & Route', icon: UploadCloud, count: undefined },
                {
                  id: 'vetter',
                  label: 'Audio Vetter',
                  icon: ShieldCheck,
                  count: vetterBadge.pending > 0 ? vetterBadge.pending : undefined,
                },
                { id: 'streaming', label: 'Streaming Sync', icon: Cloud, count: stats.streaming_tracks },
                {
                  id: 'backup',
                  label: 'Backup & Restore',
                  icon: HardDrive,
                  count: pendingRelinkCount > 0 ? pendingRelinkCount : undefined,
                },
              ] as const
            ).map((item) => {
              const Icon = item.icon;
              const isActive = activeView === item.id;
              const isVetterRunning = item.id === 'vetter' && vetterBadge.running;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveView(item.id)}
                  title={sidebarCollapsed ? `${item.label}${item.count !== undefined ? ` (${item.count})` : ''}` : undefined}
                  aria-label={item.label}
                  className={`relative w-full ${
                    sidebarCollapsed ? 'px-0 py-2.5 justify-center' : 'px-2.5 py-[9px] justify-between'
                  } rounded-[4px] text-[13px] font-medium leading-[1.23] flex items-center transition-colors ${
                    isActive
                      ? 'bg-white/[0.06] text-white'
                      : 'text-white/60 hover:text-white hover:bg-white/[0.03]'
                  }`}
                >
                  {isActive && !sidebarCollapsed && (
                    <span className="absolute left-0 top-2.5 w-0.5 h-4 bg-[#3FE0F0]" />
                  )}
                  <span className="flex items-center gap-3">
                    <Icon
                      className={`w-[18px] h-[18px] shrink-0 ${isActive ? 'text-white' : 'text-white/30'}`}
                      aria-hidden="true"
                    />
                    {!sidebarCollapsed && <span>{item.label}</span>}
                  </span>
                  {!sidebarCollapsed && (isVetterRunning || item.count !== undefined) && (
                    <span className="flex items-center gap-1.5">
                      {isVetterRunning && (
                        <span
                          className="w-2 h-2 rounded-full bg-[#3FE0F0] animate-pulse shrink-0"
                          title="Audio Vetter batch running"
                          aria-label="Running"
                        />
                      )}
                      {item.count !== undefined && (
                        <span
                          className={`font-mono-tech text-[11px] ${
                            item.id === 'backup' && pendingRelinkCount > 0
                              ? 'px-1.5 py-0.5 rounded-[4px] bg-amber-500/20 text-amber-300 font-semibold'
                              : isActive
                              ? 'text-white/50'
                              : 'text-white/35'
                          }`}
                        >
                          {item.count}
                        </span>
                      )}
                    </span>
                  )}
                  {sidebarCollapsed && (isVetterRunning || (item.count !== undefined && item.count > 0)) && (
                    <span
                      className={`absolute top-1.5 right-2 w-1.5 h-1.5 rounded-full ${
                        isVetterRunning
                          ? 'bg-[#3FE0F0] animate-pulse'
                          : item.id === 'backup' && pendingRelinkCount > 0
                          ? 'bg-amber-400'
                          : 'bg-[#3FE0F0]'
                      }`}
                    />
                  )}
                </button>
              );
            })}
          </nav>

          {/* Library Queue & Done Sub-Nav */}
          {!sidebarCollapsed && (
            <div className="ml-[18px] py-2 border-l border-white/[0.08] flex flex-col gap-0.5">
              <button
                type="button"
                onClick={() => {
                  setLibraryTab('queue');
                  if (activeView !== 'library') setActiveView('library');
                }}
                className={`w-full px-2.5 py-[7px] text-[12px] leading-[1.25] flex items-center justify-between transition-colors ${
                  activeView === 'library' && libraryTab === 'queue'
                    ? 'text-white font-medium'
                    : 'text-white/55 hover:text-white font-normal'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Clock
                    className={`w-3.5 h-3.5 ${
                      activeView === 'library' && libraryTab === 'queue' ? 'text-[#3FE0F0]' : 'text-white/25'
                    }`}
                    aria-hidden="true"
                  />
                  <span>Queue (To Update)</span>
                </span>
                <span
                  className={`font-mono-tech text-[11px] ${
                    activeView === 'library' && libraryTab === 'queue' ? 'text-white/60' : 'text-white/35'
                  }`}
                >
                  {queueTracks.length}
                </span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setLibraryTab('done');
                  if (activeView !== 'library') setActiveView('library');
                }}
                className={`w-full px-2.5 py-[7px] text-[12px] leading-[1.25] flex items-center justify-between transition-colors ${
                  activeView === 'library' && libraryTab === 'done'
                    ? 'text-white font-medium'
                    : 'text-white/55 hover:text-white font-normal'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <CheckCircle2
                    className={`w-3.5 h-3.5 ${
                      activeView === 'library' && libraryTab === 'done' ? 'text-[#3FE0F0]' : 'text-white/25'
                    }`}
                    aria-hidden="true"
                  />
                  <span>Done (Labeled)</span>
                </span>
                <span
                  className={`font-mono-tech text-[11px] ${
                    activeView === 'library' && libraryTab === 'done' ? 'text-white/60' : 'text-white/35'
                  }`}
                >
                  {doneTracks.length}
                </span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setLibraryTab('all');
                  if (activeView !== 'library') setActiveView('library');
                }}
                className={`w-full px-2.5 py-[7px] text-[12px] leading-[1.25] flex items-center justify-between transition-colors ${
                  activeView === 'library' && libraryTab === 'all'
                    ? 'text-white font-medium'
                    : 'text-white/55 hover:text-white font-normal'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Layers
                    className={`w-3.5 h-3.5 ${
                      activeView === 'library' && libraryTab === 'all' ? 'text-[#3FE0F0]' : 'text-white/25'
                    }`}
                    aria-hidden="true"
                  />
                  <span>All Tracks</span>
                </span>
                <span
                  className={`font-mono-tech text-[11px] ${
                    activeView === 'library' && libraryTab === 'all' ? 'text-white/60' : 'text-white/35'
                  }`}
                >
                  {tracks.length}
                </span>
              </button>
            </div>
          )}

          {/* All Crates List in Sidebar */}
          {sidebarCollapsed ? (
            <div className="pt-2 border-t border-white/[0.06] flex flex-col items-center gap-1.5">
              <button
                type="button"
                onClick={() => setSidebarCollapsed(false)}
                title={`Expand All Crates (${seratoCrates.length})`}
                aria-label="Expand All Crates"
                className="w-10 h-9 rounded-[4px] text-white/50 hover:text-white hover:bg-white/[0.04] flex items-center justify-center transition-colors"
              >
                <Box className="w-4 h-4 text-[#3FE0F0]" aria-hidden="true" />
              </button>
            </div>
          ) : (
            <div className="flex-1 min-h-0 flex flex-col">
              <div className="pt-5 pb-2 px-2.5 flex items-center justify-between shrink-0">
                <span className="text-[10px] font-semibold uppercase tracking-[1.5px] text-white/40 whitespace-pre">
                  {`ALL CRATES  ${seratoCrates.length}`}
                </span>
                <div className="flex items-center gap-3">
                  <button
                    type="button"
                    onClick={() => {
                      setTargetRowForNewGenre(null);
                      setShowAddGenreModal(true);
                    }}
                    title="Add Genre / Crate"
                    aria-label="Add Genre"
                    className="text-white/30 hover:text-white transition-colors"
                  >
                    <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setActiveManageGenre(sortedGenreNames[0] || Object.keys(genreTaxonomy)[0] || '');
                      setShowManageTaxonomyModal(true);
                    }}
                    title="Manage Genres & Sub-Genres"
                    aria-label="Manage Genres"
                    className="text-white/30 hover:text-white transition-colors"
                  >
                    <SlidersHorizontal className="w-3.5 h-3.5" aria-hidden="true" />
                  </button>
                </div>
              </div>
              {crateTree.length === 0 ? (
                <div className="mx-2 px-2.5 py-3 rounded-[4px] bg-[#0c0d0f] cf-ring-soft text-[11px] text-white/50 leading-relaxed">
                  No crates created yet. Crates and subcrates built in CrateForge will appear here.
                </div>
              ) : (
                <ul className="space-y-0.5 flex-1 min-h-[120px] overflow-y-auto pr-0.5">
                  {crateTree.map((group) => {
                    const hasChildren = group.subcrates.length > 0;
                    const isCollapsed = Boolean(collapsedParents[group.parentName]);
                    const parentFile =
                      group.parentCrate?.filename ||
                      group.subcrates[0]?.filename ||
                      `${group.parentName}.crate`;
                    const parentTrackCount =
                      group.parentCrate?.track_count ??
                      group.subcrates.reduce((acc, s) => acc + s.track_count, 0);
                    const isParentSelected =
                      activeView === 'crate_detail' &&
                      activeInspectedCrate?.filename === group.parentCrate?.filename;

                    return (
                      <li key={group.parentName} className="space-y-0.5">
                        {/* Parent Crate Row (32x32 Square Tile + Two-Line Stack) */}
                        <div
                          className={`group relative flex items-center gap-2.5 rounded-[4px] px-2.5 py-1.5 transition-colors ${
                            isParentSelected
                              ? 'bg-white/[0.06]'
                              : 'hover:bg-white/[0.03]'
                          }`}
                        >
                          {isParentSelected && (
                            <span className="absolute left-0 top-2.5 w-0.5 h-5 bg-[#3FE0F0]" />
                          )}
                          <button
                            type="button"
                            data-crate-context="true"
                            title="Click to view crate tracks. Right-click to rename or manage crate."
                            onContextMenu={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              setCrateContextMenu({
                                x: e.clientX,
                                y: e.clientY,
                                itemType: 'genre',
                                name: group.parentName,
                                cratePath: parentFile,
                              });
                            }}
                            onClick={() => navigateTo('crate_detail', parentFile)}
                            className="flex-1 flex items-center gap-2.5 text-left min-w-0"
                          >
                            <div className="w-8 h-8 rounded-[2px] bg-[#16171b] shrink-0 flex items-center justify-center">
                              <Box
                                className={`w-4 h-4 ${
                                  isParentSelected ? 'text-[#3FE0F0]' : 'text-white/50'
                                }`}
                                aria-hidden="true"
                              />
                            </div>
                            <div className="min-w-0 flex-1">
                              <div className="text-[13px] font-medium leading-[1.23] text-white truncate">
                                {group.parentName}
                              </div>
                              <div className="text-[11px] leading-[1.18] text-white/45 truncate mt-0.5">
                                {hasChildren
                                  ? `${group.subcrates.length} subcrate${group.subcrates.length === 1 ? '' : 's'} · ${parentTrackCount} track${parentTrackCount === 1 ? '' : 's'}`
                                  : `${parentTrackCount} track${parentTrackCount === 1 ? '' : 's'}`}
                              </div>
                            </div>
                          </button>
                          {hasChildren && (
                            <button
                              type="button"
                              onClick={(e) => toggleParentCrateCollapse(group.parentName, e)}
                              aria-expanded={!isCollapsed}
                              aria-label={`Toggle ${group.parentName} subcrates`}
                              className="p-1 text-white/25 hover:text-white transition-colors shrink-0"
                            >
                              {isCollapsed ? (
                                <ChevronRight className="w-3.5 h-3.5" aria-hidden="true" />
                              ) : (
                                <ChevronDown className="w-3.5 h-3.5" aria-hidden="true" />
                              )}
                            </button>
                          )}
                        </div>

                        {/* Nested Subcrate Rows (24x24 Square Tile + Label + Right Count) */}
                        {hasChildren && !isCollapsed && (
                          <ul className="space-y-0.5">
                            {group.subcrates.map((sub) => {
                              const isSubSelected =
                                activeView === 'crate_detail' &&
                                activeInspectedCrate?.filename === sub.filename;
                              return (
                                <li key={sub.filename}>
                                  <button
                                    type="button"
                                    data-crate-context="true"
                                    title="Click to view crate tracks. Right-click to rename or manage crate."
                                    onContextMenu={(e) => {
                                      e.preventDefault();
                                      e.stopPropagation();
                                      setCrateContextMenu({
                                        x: e.clientX,
                                        y: e.clientY,
                                        itemType: 'subgenre',
                                        name: sub.subcrate || 'Subcrate',
                                        parentGenre: group.parentName,
                                        cratePath: sub.filename,
                                      });
                                    }}
                                    onClick={() => navigateTo('crate_detail', sub.filename)}
                                    className={`relative w-full pl-8 pr-2.5 py-1 rounded-[4px] text-left flex items-center gap-2.5 transition-colors ${
                                      isSubSelected
                                        ? 'bg-white/[0.06] text-white'
                                        : 'text-white/70 hover:text-white hover:bg-white/[0.03]'
                                    }`}
                                  >
                                    {isSubSelected && (
                                      <span className="absolute left-0 top-1.5 w-0.5 h-4 bg-[#3FE0F0]" />
                                    )}
                                    <div className="w-6 h-6 rounded-[2px] bg-[#121316] shrink-0 flex items-center justify-center">
                                      <Box
                                        className={`w-3 h-3 ${
                                          isSubSelected ? 'text-[#3FE0F0]' : 'text-white/30'
                                        }`}
                                        aria-hidden="true"
                                      />
                                    </div>
                                    <span className="flex-1 text-[12px] leading-[1.25] truncate">
                                      {sub.subcrate}
                                    </span>
                                    <span className="font-mono-tech text-[10px] text-white/35 shrink-0">
                                      {sub.track_count}
                                    </span>
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          )}
        </div>

        {/* Quiet Sidebar Telemetry Footer */}
        {sidebarCollapsed ? (
          <div className="p-2.5 border-t border-white/[0.06] flex flex-col items-center gap-2">
            <button
              type="button"
              onClick={() => setActiveView('backup')}
              title={`Auto-Save is ${autoSaveEnabled ? 'ON' : 'OFF'} — Click for Backups`}
              aria-label={`Auto-Save ${autoSaveEnabled ? 'ON' : 'OFF'}`}
              className="w-10 h-9 rounded-[4px] bg-[#0c0d0f] hover:bg-white/[0.08] cf-ring flex items-center justify-center transition-colors"
            >
              <ShieldCheck
                className={`w-4 h-4 ${autoSaveEnabled ? 'text-[#3FE0F0]' : 'text-white/40'}`}
                aria-hidden="true"
              />
            </button>
          </div>
        ) : (
          <div className="mx-2.5 pt-3.5 pb-5 px-1.5 border-t border-white/[0.06] flex flex-col gap-2">
            <div className="flex items-center justify-between">
              <button
                type="button"
                onClick={() => setActiveView('backup')}
                className="flex items-center gap-2 text-[12px] font-medium text-white/80 hover:text-white transition-colors"
                title="Manage CrateForge Auto-Save & Library Backups"
              >
                <ShieldCheck
                  className="w-3.5 h-3.5 text-white/40"
                  aria-hidden="true"
                />
                <span>Auto-Save</span>
              </button>
              <button
                type="button"
                role="switch"
                aria-checked={autoSaveEnabled}
                aria-label="Toggle Auto-Save"
                onClick={() => void handleToggleAutoSave()}
                className="cf-switch cursor-pointer"
                data-on={autoSaveEnabled ? 'true' : 'false'}
              />
            </div>
            <div className="font-mono-tech text-[9.5px] leading-[1.3] tracking-[-0.2px] text-white/40 truncate">
              {stats.local_tracks} Local APFS · {stats.streaming_tracks} Cloud · {stats.average_bpm.toFixed(1)} BPM
            </div>
            <div className="font-mono-tech text-[9.5px] leading-[1.3] text-white/30 truncate">
              GEOB Cue/Grid Safe · UTF-16BE TLV
            </div>
          </div>
        )}
      </aside>

      {/* Main Content Canvas */}
      <main className="flex-1 min-w-0 flex flex-col pb-24">
        {/* Sticky Top Navigation Bar */}
        <header className="px-8 py-3.5 flex items-center justify-between sticky top-0 z-30 bg-[#050506]/90 backdrop-blur-xl border-b border-white/[0.06]">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleNavBack}
              disabled={!canGoBack}
              aria-label="Navigate back"
              title="Back"
              className="w-[30px] h-[30px] rounded-full bg-white/[0.06] hover:bg-white/[0.1] text-white flex items-center justify-center transition-colors disabled:bg-white/[0.03] disabled:text-white/15 disabled:cursor-not-allowed"
            >
              <ChevronLeft className="w-4 h-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={handleNavForward}
              disabled={!canGoForward}
              aria-label="Navigate forward"
              title="Forward"
              className="w-[30px] h-[30px] rounded-full bg-white/[0.06] hover:bg-white/[0.1] text-white flex items-center justify-center transition-colors disabled:bg-white/[0.03] disabled:text-white/15 disabled:cursor-not-allowed"
            >
              <ChevronRight className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>

          <div className="flex items-center gap-3">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (activeView === 'streaming') {
                  void loadStreamingBrowser(
                    streamProvider,
                    selectedStreamPlaylistId,
                    streamSearchQuery,
                    streamGenreFilter,
                    streamStatusFilter
                  );
                } else if (activeView !== 'library') {
                  setActiveView('library');
                }
              }}
              className="relative"
            >
              <Search
                className="w-3.5 h-3.5 text-white/30 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                aria-hidden="true"
              />
              <input
                type="search"
                value={activeView === 'streaming' ? streamSearchQuery : searchQuery}
                onChange={(e) => {
                  if (activeView === 'streaming') {
                    setStreamSearchQuery(e.target.value);
                  } else {
                    setSearchQuery(e.target.value);
                  }
                }}
                placeholder={
                  activeView === 'streaming'
                    ? `Search ${streamProvider.toUpperCase()} playlists`
                    : 'Search tracks, artists, genres, or keys'
                }
                aria-label="Global search"
                className="w-[320px] max-w-[44vw] h-[34px] rounded-[4px] bg-[#111214] pl-9 pr-3 text-[12px] text-white placeholder:text-white/40 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50 transition-colors"
              />
            </form>

            <button
              type="button"
              onClick={() => setActiveView('backup')}
              title="Serato & Auto-Save Sync Status"
              className="hidden sm:inline-flex h-[34px] px-3 rounded-[4px] cf-ring items-center gap-2 text-[12px] font-medium text-white/80 hover:text-white hover:bg-white/[0.04] transition-colors"
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  autoSaveEnabled ? 'bg-[#3FE0F0]' : 'bg-white/30'
                }`}
              />
              <span>Serato Sync</span>
              {pendingRelinkCount > 0 && (
                <span className="text-amber-300 font-semibold font-mono-tech text-[11px]">· {pendingRelinkCount}</span>
              )}
            </button>
          </div>
        </header>

        {/* Toast Notifications Region */}
        <div
          role="region"
          aria-label="Notifications"
          className="fixed bottom-24 right-6 z-50 pointer-events-none"
        >
          <div aria-live="polite" aria-atomic="true">
            {toastMessage && (
              <div
                onMouseEnter={() => setToastPaused(true)}
                onMouseLeave={() => setToastPaused(false)}
                onFocus={() => setToastPaused(true)}
                onBlur={(e) => {
                  if (!e.currentTarget.contains(e.relatedTarget as Node)) {
                    setToastPaused(false);
                  }
                }}
                className="cf-toast pointer-events-auto flex items-center gap-2.5 px-4 py-2.5 rounded-[4px] bg-[#16171b] border border-white/[0.14] text-white text-xs shadow-2xl max-w-md"
              >
                <CheckCircle2 className="w-4 h-4 text-[#3FE0F0] shrink-0" aria-hidden="true" />
                <span className="flex-1 leading-snug">{toastMessage}</span>
                {toastAction && (
                  <button
                    type="button"
                    disabled={isUndoingMerge}
                    onClick={() => {
                      toastAction.onClick();
                    }}
                    className="px-2.5 py-1 rounded-[3px] bg-[#3FE0F0]/15 hover:bg-[#3FE0F0]/25 border border-[#3FE0F0]/40 text-[#3FE0F0] font-semibold text-[11px] flex items-center gap-1 shrink-0 transition-colors cursor-pointer"
                  >
                    <Undo2 className="w-3 h-3" aria-hidden="true" />
                    <span>{isUndoingMerge ? 'Undoing…' : toastAction.label}</span>
                  </button>
                )}
                <button
                  type="button"
                  aria-label="Dismiss notification"
                  onClick={() => {
                    setToastMessage(null);
                    setToastAction(null);
                    setToastPaused(false);
                  }}
                  className="p-1 rounded-[3px] text-white/50 hover:text-white hover:bg-white/[0.08] shrink-0 transition-colors cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" aria-hidden="true" />
                </button>
              </div>
            )}
          </div>
        </div>

        {/* VIEW 1: LIBRARY (Brilliant Design System Hero + Filter + Track Table) */}
        {activeView === 'library' && (
          <div className="flex-1 flex flex-col tidal-hero-wash px-8 pt-8 pb-6">
            <div className="max-w-[1440px] w-full mx-auto flex-1 flex flex-col gap-6">
              {/* Hero Header */}
              <div className="flex flex-wrap items-end gap-7">
                {/* 176x176 2x2 Genre Collage Tile */}
                <div className="w-[176px] h-[176px] shrink-0 grid grid-cols-2 grid-rows-2 select-none">
                  {(() => {
                    const preferred = ['House', 'Techno', 'Drum & Bass', 'Disco'];
                    const avail = uniqueGenres.filter((g) => g !== 'ALL');
                    const picked = preferred.filter((g) => avail.includes(g));
                    const rest = avail.filter((g) => !picked.includes(g));
                    const collageGenres = [0, 1, 2, 3].map(
                      (i) => picked[i] || rest[i - picked.length] || preferred[i]
                    );
                    const qStyles = [
                      'bg-[linear-gradient(135deg,#2a2f38_0%,#121417_100%)]',
                      'bg-[linear-gradient(135deg,#1b2a33_0%,#0b0e11_100%)]',
                      'bg-[linear-gradient(135deg,#24202e_0%,#0e0d12_100%)]',
                      'bg-[linear-gradient(135deg,#2e2620_0%,#120f0c_100%)]',
                    ];
                    return collageGenres.map((g, idx) => (
                      <div
                        key={`${g}-${idx}`}
                        className={`${qStyles[idx]} p-2.5 flex items-end`}
                      >
                        <span className="text-[11px] font-semibold leading-[1.18] text-white truncate">
                          {g}
                        </span>
                      </div>
                    ));
                  })()}
                </div>

                {/* Hero Title + Metadata */}
                <div className="min-w-0 flex-1 flex flex-col gap-2.5">
                  <div className="text-[10px] font-semibold uppercase tracking-[2px] text-white/50">
                    COLLECTION
                  </div>
                  <h1 className="text-[56px] font-bold leading-[1.21] tracking-[-2.2px] text-white">
                    Library
                  </h1>
                  <p className="text-[11px] font-mono-tech text-white/55 truncate">
                    {paths.library_root} · {filteredTracks.length} of {tracks.length} tracks
                  </p>
                  <div className="flex flex-wrap items-center gap-3.5">
                    <span className="text-[12px] font-medium text-white/70 whitespace-pre">
                      {`${tracks.length} tracks   ·   avg ${stats.average_bpm.toFixed(1)} BPM   ·   ${seratoCrates.length} crates`}
                    </span>
                    <span className="text-[10px] font-mono-tech font-medium uppercase tracking-[1px] text-[#3FE0F0] select-none">
                      MAX · SERATO SYNC
                    </span>
                  </div>
                </div>
              </div>

              {/* Hero Action Row */}
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-2.5">
                  <button
                    type="button"
                    disabled={filteredTracks.length === 0 && tracks.length === 0}
                    onClick={() => handleHeroPlay(filteredTracks.length > 0 ? filteredTracks : tracks)}
                    className="cf-btn-primary !px-[22px] disabled:cursor-not-allowed"
                  >
                    {playingTrack &&
                    isPlaying &&
                    (filteredTracks.length > 0 ? filteredTracks : tracks).some((t) =>
                      isTrackCurrentlyLoaded(t)
                    ) ? (
                      <>
                        <Pause className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                        <span>Pause</span>
                      </>
                    ) : (
                      <>
                        <Play className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                        <span>Play</span>
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    disabled={filteredTracks.length === 0 && tracks.length === 0}
                    onClick={() => handleShufflePlay(filteredTracks.length > 0 ? filteredTracks : tracks)}
                    className="cf-btn-pill !px-[18px] disabled:cursor-not-allowed"
                  >
                    <Shuffle className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Shuffle</span>
                  </button>
                  {renderAutoAdvanceToggle('hero')}
                </div>

                {/* Inline Icon + Label Quick Actions */}
                <div className="flex flex-wrap items-center gap-6">
                  <button
                    type="button"
                    onClick={() => setActiveView('ingest')}
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors"
                  >
                    <UploadCloud className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>Ingest</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveView('synthesizer')}
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors"
                  >
                    <Sparkles className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>AI Set</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setActiveManageGenre(sortedGenreNames[0] || Object.keys(genreTaxonomy)[0] || '');
                      setShowManageTaxonomyModal(true);
                    }}
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors"
                  >
                    <SlidersHorizontal className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>Genres</span>
                  </button>
                  <input
                    ref={csvInputRef}
                    type="file"
                    accept=".csv,text/csv"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) void handleImportSeratoCsv(f);
                      e.target.value = '';
                    }}
                  />
                  <button
                    type="button"
                    onClick={() => csvInputRef.current?.click()}
                    title="Import Serato CSV and normalize legacy genres onto canonical taxonomy"
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors"
                  >
                    <UploadCloud className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>Import CSV</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleExportSeratoCsv()}
                    title="Export library CSV with Genre formatted as [Primary Genre] - [Subgenre]"
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors"
                  >
                    <Download className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>Export CSV</span>
                  </button>
                  {tracks.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setDeleteTrackModal({ type: 'all', count: tracks.length })}
                      title="Remove all tracks from CrateForge library (clears library)"
                      className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-red-400 transition-colors"
                    >
                      <Trash2 className="w-4 h-4 text-white/40" aria-hidden="true" />
                      <span>Clear</span>
                    </button>
                  )}
                </div>
              </div>

              {/* Underline Tabs + Filter Selects Row */}
              <div className="flex items-center justify-between gap-4 border-b border-white/[0.08] overflow-x-auto no-scrollbar">
                <div className="flex items-center gap-7 shrink-0">
                  <button
                    type="button"
                    onClick={() => setLibraryTab('queue')}
                    className={`relative pb-3 text-[13px] inline-flex items-center gap-2 whitespace-nowrap shrink-0 transition-colors ${
                      libraryTab === 'queue'
                        ? 'text-white font-semibold'
                        : 'text-white/50 hover:text-white font-medium'
                    }`}
                  >
                    <span>Queue (Needs Tagging)</span>
                    <span
                      className={`font-mono-tech text-[11px] ${
                        libraryTab === 'queue' ? 'text-[#3FE0F0]' : 'text-white/35'
                      }`}
                    >
                      {queueTracks.length}
                    </span>
                    {libraryTab === 'queue' && (
                      <span className="absolute inset-x-0 bottom-0 h-[2px] bg-white" />
                    )}
                  </button>

                  <button
                    type="button"
                    onClick={() => setLibraryTab('done')}
                    className={`relative pb-3 text-[13px] inline-flex items-center gap-2 whitespace-nowrap shrink-0 transition-colors ${
                      libraryTab === 'done'
                        ? 'text-white font-semibold'
                        : 'text-white/50 hover:text-white font-medium'
                    }`}
                  >
                    <span>Done (Labeled &amp; Crating)</span>
                    <span
                      className={`font-mono-tech text-[11px] ${
                        libraryTab === 'done' ? 'text-[#3FE0F0]' : 'text-white/35'
                      }`}
                    >
                      {doneTracks.length}
                    </span>
                    {libraryTab === 'done' && (
                      <span className="absolute inset-x-0 bottom-0 h-[2px] bg-white" />
                    )}
                  </button>

                  <button
                    type="button"
                    onClick={() => setLibraryTab('all')}
                    className={`relative pb-3 text-[13px] inline-flex items-center gap-2 whitespace-nowrap shrink-0 transition-colors ${
                      libraryTab === 'all'
                        ? 'text-white font-semibold'
                        : 'text-white/50 hover:text-white font-medium'
                    }`}
                  >
                    <span>All Tracks</span>
                    <span
                      className={`font-mono-tech text-[11px] ${
                        libraryTab === 'all' ? 'text-[#3FE0F0]' : 'text-white/35'
                      }`}
                    >
                      {tracks.length}
                    </span>
                    {libraryTab === 'all' && (
                      <span className="absolute inset-x-0 bottom-0 h-[2px] bg-white" />
                    )}
                  </button>
                </div>

                {/* Genre, Key & Source Filters */}
                <div className="flex items-center gap-2 pb-2.5 shrink-0 whitespace-nowrap">
                  <select
                    value={genreFilter}
                    onChange={(e) => setGenreFilter(e.target.value)}
                    aria-label="Filter by genre"
                    className="h-7 max-w-[170px] truncate px-2.5 rounded-[4px] bg-transparent cf-ring text-[12px] text-white/80 focus:outline-none"
                  >
                    {uniqueGenres.map((g) => (
                      <option key={g} value={g} className="bg-[#0c0d0f] text-white">
                        {g === 'ALL' ? 'All Genres' : g}
                      </option>
                    ))}
                  </select>

                  <select
                    value={camelotFilter || ''}
                    onChange={(e) => setCamelotFilter(e.target.value || null)}
                    aria-label="Filter by Camelot harmonic key"
                    className="h-7 px-2.5 rounded-[4px] bg-transparent cf-ring text-[12px] text-white/80 focus:outline-none"
                  >
                    <option value="" className="bg-[#0c0d0f] text-white">
                      All Keys
                    </option>
                    {CAMELOT_SPOKES.map((k) => (
                      <option key={k} value={k} className="bg-[#0c0d0f] text-white">
                        Key {k}
                      </option>
                    ))}
                  </select>

                  <div className="h-7 flex items-center bg-[#111214] border border-white/[0.1] p-0.5 rounded-[4px]">
                    {(['all', 'local', 'streaming'] as const).map((src) => (
                      <button
                        key={src}
                        type="button"
                        onClick={() => setSourceFilter(src)}
                        className={`h-full px-2.5 rounded-[3px] text-[12px] capitalize transition-colors ${
                          sourceFilter === src
                            ? 'bg-[#24262b] text-white font-medium'
                            : 'text-white/50 hover:text-white'
                        }`}
                      >
                        {src}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {/* Inline Filter Bar */}
              <search className="w-full">
                <div className="relative w-full">
                  <Search
                    className="w-3.5 h-3.5 text-white/25 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                    aria-hidden="true"
                  />
                  <input
                    type="search"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Filter tracks by artist, title, sub-genre, or harmonic key"
                    aria-label="Search tracks"
                    className="w-full h-9 rounded-[4px] bg-[#0e0f11] cf-ring-faint pl-9 pr-3.5 text-[12px] text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50 transition-colors"
                  />
                </div>
              </search>

              {/* Batch Action Toolbar when 1 or more tracks are selected */}
              {selectedLibraryCount > 0 && (
                <div className="flex items-center justify-between px-4 py-2.5 rounded-[4px] bg-[#0c0d0f] cf-ring-soft">
                  <div className="flex items-center gap-3">
                    <span className="text-[12px] font-semibold text-white font-mono-tech">
                      {selectedLibraryCount} {selectedLibraryCount === 1 ? 'track' : 'tracks'} selected
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        if (isAllFilteredSelected) {
                          setSelectedLibraryIds({});
                        } else {
                          const next: Record<number, boolean> = {};
                          filteredTracks.forEach((t) => { next[t.id] = true; });
                          setSelectedLibraryIds(next);
                        }
                      }}
                      className="text-[12px] text-white/65 hover:text-white underline transition-colors"
                    >
                      {isAllFilteredSelected ? 'Deselect All' : `Select All (${filteredTracks.length})`}
                    </button>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setSelectedLibraryIds({})}
                      className="h-8 px-3 rounded-[4px] cf-ring text-[12px] text-white/65 hover:text-white hover:bg-white/[0.06] font-medium transition-colors"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleOpenBatchSmartSuggest()}
                      title="Analyze each selected track individually by its sound, rhythm & vibe"
                      className="h-8 px-3.5 rounded-full cf-ring-strong text-white hover:bg-white/[0.06] text-[12px] font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
                    >
                      <Sparkles className="w-3.5 h-3.5 text-[#3FE0F0]" />
                      <span>Suggest Each ({selectedLibraryCount})</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => openBatchLabelModal()}
                      className="h-8 px-4 rounded-full bg-white hover:bg-white/90 text-[#050506] text-[12px] font-semibold inline-flex items-center gap-1.5 transition-colors cursor-pointer"
                    >
                      <SlidersHorizontal className="w-3.5 h-3.5" />
                      <span>Batch Label Genre &amp; Sub-Genre ({selectedLibraryCount})</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const selectedIds = Object.keys(selectedLibraryIds)
                          .map(Number)
                          .filter((id) => selectedLibraryIds[id]);
                        setDeleteTrackModal({
                          type: 'batch',
                          ids: selectedIds,
                          count: selectedIds.length,
                        });
                      }}
                      className="h-8 px-3.5 rounded-full bg-red-600/80 hover:bg-red-600 text-white text-[12px] font-semibold inline-flex items-center gap-1.5 transition-colors"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                      <span>Remove ({selectedLibraryCount})</span>
                    </button>
                  </div>
                </div>
              )}

              {/* Borderless Track Table */}
              <div className="relative group flex-1 flex flex-col min-h-0">
                {/* Horizontal Scroll Cue Indicators on Hover */}
                {canScrollLeft && (
                  <button
                    type="button"
                    onClick={() => {
                      libraryTableRef.current?.scrollBy({ left: -260, behavior: 'smooth' });
                    }}
                    aria-label="Scroll table left"
                    className="absolute left-2 top-14 z-20 px-2.5 py-1.5 rounded-[4px] bg-[#111214]/95 hover:bg-white/[0.08] text-white cf-ring shadow-2xl opacity-0 group-hover:opacity-100 transition-opacity flex items-center gap-1 text-xs font-medium backdrop-blur-md cursor-pointer"
                  >
                    <ChevronLeft className="w-4 h-4 text-[#3FE0F0]" />
                  </button>
                )}
                {canScrollRight && (
                  <button
                    type="button"
                    onClick={() => {
                      libraryTableRef.current?.scrollBy({ left: 260, behavior: 'smooth' });
                    }}
                    aria-label="Scroll table right for more columns"
                    className="absolute right-3 top-14 z-20 px-3 py-1.5 rounded-[4px] bg-[#111214]/95 hover:bg-white/[0.08] text-white cf-ring shadow-2xl opacity-0 group-hover:opacity-100 transition-opacity flex items-center gap-1.5 text-xs font-semibold backdrop-blur-md cursor-pointer"
                  >
                    <span>More Columns</span>
                    <ChevronRight className="w-4 h-4 text-[#3FE0F0]" />
                  </button>
                )}

                <div
                  ref={libraryTableRef}
                  onScroll={() => checkTableScroll(libraryTableRef.current)}
                  tabIndex={0}
                  role="region"
                  aria-labelledby="library-table-caption"
                  className="table-wrapper flex-1"
                >
                  <table className="text-left text-xs">
                    <caption id="library-table-caption" className="sr-only">
                      CrateForge Indexed Audio and Streaming Track Library
                    </caption>
                    <thead className="bg-[#050506]/95 backdrop-blur-md text-white/40 uppercase tracking-[1.2px] text-[10px] font-semibold border-b border-white/[0.06]">
                      <tr>
                        <th scope="col" className="h-8 px-3 w-16 font-semibold select-none whitespace-nowrap">
                          <div className="flex items-center gap-4">
                            <input
                              type="checkbox"
                              checked={isAllFilteredSelected}
                              onChange={(e) => {
                                if (e.target.checked) {
                                  const next: Record<number, boolean> = {};
                                  filteredTracks.forEach((t) => { next[t.id] = true; });
                                  setSelectedLibraryIds(next);
                                } else {
                                  setSelectedLibraryIds({});
                                }
                              }}
                              aria-label="Select all filtered tracks"
                              className="rounded-[3px] border-white/30 bg-transparent text-[#3FE0F0] focus:ring-0 focus:ring-offset-0 cursor-pointer w-3.5 h-3.5 accent-[#3FE0F0]"
                            />
                            <span>#</span>
                          </div>
                        </th>
                        <th scope="col" className="h-8 pr-3 font-semibold whitespace-nowrap">
                          Title
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold whitespace-nowrap">
                          Artist
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold whitespace-nowrap">
                          Genre / Sub-Genre
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold whitespace-nowrap">
                          BPM
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold whitespace-nowrap">
                          Key
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold whitespace-nowrap">
                          Source
                        </th>
                        <th scope="col" className="h-8 pl-2 pr-3 text-right font-semibold whitespace-nowrap">
                          <span className="sr-only">Actions</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredTracks.length > 0 ? (
                        filteredTracks.map((tr, idx) => {
                          const isLoaded = isTrackCurrentlyLoaded(tr);
                          const isRowPlaying = isLoaded && isPlaying;
                          const isChecked = Boolean(selectedLibraryIds[tr.id]);
                          const srcMeta = getTrackSourceMeta(tr.source_type, tr.cloud_id);
                          const coverGrad = getCoverGradient(`${tr.genre}-${tr.artist}-${tr.title}`);
                          const coverMono = getCoverMonogram(tr.title, tr.artist);

                          return (
                            <tr
                              key={tr.id}
                              onContextMenu={(e) => openTrackContextMenu(e, tr)}
                              className={`h-[60px] hover:bg-white/[0.03] transition-colors group ${
                                isLoaded || isChecked ? 'bg-white/[0.04]' : ''
                              }`}
                            >
                              <td className="px-3 w-16 select-none whitespace-nowrap align-middle">
                                <div className="flex items-center gap-4">
                                  <input
                                    type="checkbox"
                                    checked={isChecked}
                                    onChange={(e) => {
                                      setSelectedLibraryIds((prev) => ({
                                        ...prev,
                                        [tr.id]: e.target.checked,
                                      }));
                                    }}
                                    aria-label={`Select ${tr.title}`}
                                    className="rounded-[3px] border-white/25 bg-transparent text-[#3FE0F0] focus:ring-0 focus:ring-offset-0 cursor-pointer w-3.5 h-3.5 accent-[#3FE0F0]"
                                  />
                                  <span
                                    className={`font-mono-tech text-[11px] w-5 select-none ${
                                      isLoaded ? 'text-[#3FE0F0] font-semibold' : 'text-white/40'
                                    }`}
                                  >
                                    {isLoaded ? (
                                      <Volume2
                                        className={`w-3.5 h-3.5 text-[#3FE0F0] ${isRowPlaying ? 'animate-pulse' : ''}`}
                                        aria-label="Currently loaded"
                                      />
                                    ) : (
                                      idx + 1
                                    )}
                                  </span>
                                </div>
                              </td>
                              <th
                                scope="row"
                                className="pr-3 font-normal text-left whitespace-nowrap align-middle"
                              >
                                <div className="flex items-center gap-3 min-w-0">
                                  <div
                                    className={`relative w-10 h-10 overflow-hidden shrink-0 bg-gradient-to-br ${coverGrad} flex items-center justify-center cursor-pointer select-none`}
                                  >
                                    <span className="text-[11px] font-bold text-white/70 cursor-pointer select-none pointer-events-none">
                                      {coverMono}
                                    </span>
                                    <button
                                      type="button"
                                      onClick={() => togglePlayTrack(tr)}
                                      aria-label={isRowPlaying ? `Pause ${tr.title}` : `Play ${tr.title}`}
                                      className={`absolute inset-0 flex items-center justify-center transition-opacity cursor-pointer select-none ${
                                        isRowPlaying
                                          ? 'bg-black/65 opacity-100 text-[#3FE0F0]'
                                          : 'bg-black/70 opacity-0 group-hover:opacity-100 focus:opacity-100 text-white'
                                      }`}
                                    >
                                      {isRowPlaying ? (
                                        <Pause className="w-4 h-4 fill-current" aria-hidden="true" />
                                      ) : (
                                        <Play className="w-4 h-4 fill-current ml-0.5" aria-hidden="true" />
                                      )}
                                    </button>
                                  </div>
                                  <div className="min-w-0 flex items-center gap-2 max-w-[230px]">
                                    <span
                                      className={`text-[13px] truncate ${
                                        isLoaded
                                          ? 'font-semibold text-[#3FE0F0]'
                                          : 'font-medium text-white'
                                      }`}
                                    >
                                      {tr.title}
                                    </span>
                                    <span
                                      title={srcMeta.label}
                                      className="text-[9px] font-mono-tech font-bold text-white/40 shrink-0 select-none"
                                    >
                                      {srcMeta.code}
                                    </span>
                                  </div>
                                </div>
                              </th>
                              <td className="px-3 text-[13px] text-white/65 max-w-[160px] truncate whitespace-nowrap align-middle">
                                {tr.artist}
                              </td>
                              <td className="px-3 whitespace-nowrap align-middle max-w-[200px]">
                                {tr.genre && tr.genre.trim() ? (
                                  <button
                                    type="button"
                                    onClick={() => openTagReviewDrawer(tr)}
                                    title={`${tr.genre}${tr.subgenre ? ` / ${tr.subgenre}` : ''} — Click to edit`}
                                    className="text-[12px] text-white/65 hover:text-white transition-colors cursor-pointer truncate max-w-[190px] text-left"
                                  >
                                    {tr.genre}
                                    {tr.subgenre ? `  /  ${tr.subgenre}` : ''}
                                  </button>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => openTagReviewDrawer(tr)}
                                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[4px] text-[11px] font-medium cf-ring text-white hover:bg-white/[0.06] transition-colors cursor-pointer"
                                  >
                                    <Plus className="w-3 h-3 text-[#3FE0F0]" />
                                    <span>Label Genre</span>
                                  </button>
                                )}
                              </td>
                              <td className="px-3 font-mono-tech text-[12px] text-white/75 whitespace-nowrap align-middle">
                                <button
                                  type="button"
                                  onClick={() => openTagReviewDrawer(tr, true)}
                                  title="Click to edit BPM, tap tempo, or half/double"
                                  className="hover:text-[#3FE0F0] hover:underline cursor-pointer transition-colors text-left font-mono-tech text-[12px]"
                                >
                                  {tr.bpm ? `${tr.bpm.toFixed(1)}` : '—'}
                                </button>
                              </td>
                              <td className="px-3 font-mono-tech text-[12px] text-white/75 whitespace-nowrap align-middle">
                                {tr.camelot_code || tr.musical_key || '—'}
                              </td>
                              <td className="px-3 text-[11px] font-semibold uppercase tracking-[1px] text-white/50 whitespace-nowrap align-middle">
                                {srcMeta.label}
                              </td>
                              <td className="pl-2 pr-3 text-right whitespace-nowrap align-middle">
                                <div className="inline-flex items-center justify-end gap-3.5">
                                  {tr.source_type === 'local' && (
                                    <button
                                      type="button"
                                      onClick={() => void handleRevealInFinder(tr)}
                                      title={`Show ${tr.title} in Finder`}
                                      aria-label={`Show ${tr.title} in Finder`}
                                      className="text-white/25 opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-white transition-all"
                                    >
                                      <Folder className="w-3.5 h-3.5" aria-hidden="true" />
                                    </button>
                                  )}
                                  <button
                                    type="button"
                                    onClick={() => openTagReviewDrawer(tr)}
                                    title={tr.genre ? `Override genre for ${tr.title}` : `Tag ${tr.title}`}
                                    aria-label={`Override genre for ${tr.title}`}
                                    className="text-white/25 hover:text-[#3FE0F0] transition-colors"
                                  >
                                    <SlidersHorizontal className="w-[15px] h-[15px]" aria-hidden="true" />
                                  </button>
                                  <button
                                    type="button"
                                    onMouseDown={(e) => e.stopPropagation()}
                                    onClick={(e) => {
                                      if (contextMenuTrack?.id === tr.id) {
                                        e.stopPropagation();
                                        closeTrackContextMenu();
                                      } else {
                                        openTrackContextMenu(e, tr);
                                      }
                                    }}
                                    title={`More actions for ${tr.title}`}
                                    aria-label={`More actions for ${tr.title}`}
                                    className="text-white/25 hover:text-white transition-colors"
                                  >
                                    <MoreHorizontal className="w-4 h-4" aria-hidden="true" />
                                  </button>
                                </div>
                              </td>
                            </tr>
                          );
                        })
                      ) : (
                        <tr>
                          <td colSpan={8} className="py-20 text-center">
                            <div className="max-w-sm mx-auto space-y-3.5">
                              <div className="w-12 h-12 rounded-[4px] bg-[#0c0d0f] cf-ring-soft flex items-center justify-center mx-auto text-white/50">
                                {libraryTab === 'queue' ? (
                                  <CheckCircle2 className="w-6 h-6 text-[#3FE0F0]" />
                                ) : (
                                  <Library className="w-6 h-6 text-[#3FE0F0]" />
                                )}
                              </div>
                              <div className="space-y-1">
                                <div className="text-sm font-semibold text-white">
                                  {tracks.length === 0
                                    ? 'Your Library is Empty'
                                    : libraryTab === 'queue'
                                    ? 'Queue is All Caught Up'
                                    : libraryTab === 'done'
                                    ? 'No Labeled Tracks Yet'
                                    : 'No matching tracks found'}
                                </div>
                                <p className="text-xs text-white/50 leading-relaxed">
                                  {tracks.length === 0
                                    ? 'CrateForge never scans or imports music automatically. Ingest tracks whenever you are ready.'
                                    : libraryTab === 'queue'
                                    ? 'All tracks in your library have been labeled and organized into Serato crates.'
                                    : libraryTab === 'done'
                                    ? `You have ${queueTracks.length} tracks waiting in your Queue to be tagged.`
                                    : 'Try searching for a different title or clearing your genre/key filter.'}
                                </p>
                              </div>
                              {tracks.length > 0 && libraryTab === 'queue' && (
                                <button
                                  type="button"
                                  onClick={() => setLibraryTab('done')}
                                  className="cf-btn-pill !h-9 !text-xs"
                                >
                                  <CheckCircle2 className="w-3.5 h-3.5 text-[#3FE0F0]" />
                                  <span>View Done Tracks ({doneTracks.length})</span>
                                </button>
                              )}
                              {tracks.length > 0 && libraryTab === 'done' && queueTracks.length > 0 && (
                                <button
                                  type="button"
                                  onClick={() => setLibraryTab('queue')}
                                  className="cf-btn-primary !h-9 !text-xs"
                                >
                                  <Clock className="w-3.5 h-3.5" />
                                  <span>Open Queue ({queueTracks.length})</span>
                                </button>
                              )}
                              {tracks.length === 0 && (
                                <button
                                  type="button"
                                  onClick={() => void handleChooseAudioFiles()}
                                  className="cf-btn-primary !h-9 !text-xs"
                                >
                                  <Plus className="w-3.5 h-3.5" />
                                  <span>Choose Audio Files from Mac…</span>
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* VIEW 2: AI SET BUILDER (Sprint 4 Conversational Crate Synthesizer) */}
        {activeView === 'synthesizer' && (
          <div className="flex-1 px-8 lg:px-[120px] pt-6 pb-6 flex flex-col gap-4 max-w-[1440px] w-full mx-auto">
            <header className="flex items-end justify-between gap-4">
              <div>
                <h1 className="text-[40px] font-bold leading-[1.2] tracking-[-1.4px] text-white">
                  AI Set Builder
                </h1>
                <p className="text-[13px] text-white/55 mt-1">
                  Natural language harmonic crate synthesizer and Serato .crate exporter
                </p>
              </div>
              <button
                type="button"
                onClick={() => setActiveView('library')}
                className="cf-btn-rect shrink-0"
              >
                Back to Library
              </button>
            </header>

            <div className="flex flex-wrap gap-2">
              {CONVERSATIONAL_PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  onClick={() => {
                    setNlPrompt(preset.prompt);
                    setCustomCrateName(preset.crateName);
                  }}
                  className={`h-8 px-3.5 rounded-full text-[12px] inline-flex items-center whitespace-pre transition-colors ${
                    nlPrompt === preset.prompt
                      ? 'bg-white text-[#050506] font-semibold'
                      : 'cf-ring-strong text-white/75 hover:text-white hover:bg-white/[0.06] font-medium'
                  }`}
                >
                  {preset.label}
                </button>
              ))}
            </div>

            <div className="rounded-[4px] bg-[#0c0d0f] cf-ring-soft p-4 flex flex-col gap-3.5">
              {/* Bring Your Own AI Model (BYOM) Selector */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div>
                  <label
                    htmlFor="ai-provider-select"
                    className="cf-label block mb-1.5"
                  >
                    AI ENGINE / PROVIDER
                  </label>
                  <select
                    id="ai-provider-select"
                    value={aiProvider}
                    onChange={(e) => {
                      const next = e.target.value;
                      setAiProvider(next);
                      const defaults: Record<string, string> = {
                        local: 'local-80d-harmonic',
                        gemini: 'gemini-2.5-flash',
                        openai: 'gpt-4o',
                        anthropic: 'claude-3-7-sonnet-latest',
                        ollama: 'llama3.2',
                        custom: 'gpt-4o-mini',
                      };
                      setAiModel(defaults[next] || '');
                    }}
                    className="w-full h-9 rounded-[3px] bg-[#141518] px-3 text-[12px] text-white focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                  >
                    <option value="local" className="bg-[#0c0d0f] text-white">Local 80-D Harmonic Vector Engine</option>
                    <option value="gemini" className="bg-[#0c0d0f] text-white">Google Gemini (gemini-2.5-flash / pro)</option>
                    <option value="openai" className="bg-[#0c0d0f] text-white">OpenAI (gpt-4o / gpt-4o-mini)</option>
                    <option value="anthropic" className="bg-[#0c0d0f] text-white">Anthropic Claude (claude-3-7-sonnet)</option>
                    <option value="ollama" className="bg-[#0c0d0f] text-white">Local Ollama (llama3.2 / qwen2.5 - Free)</option>
                    <option value="custom" className="bg-[#0c0d0f] text-white">Custom OpenAI-Compatible API (OpenRouter / Groq)</option>
                  </select>
                </div>

                <div>
                  <label htmlFor="ai-model-id" className="cf-label block mb-1.5">
                    MODEL ID
                  </label>
                  <input
                    id="ai-model-id"
                    type="text"
                    value={aiModel}
                    onChange={(e) => setAiModel(e.target.value)}
                    disabled={aiProvider === 'local'}
                    placeholder="e.g. gpt-4o, gemini-2.5-flash, llama3.2"
                    className="w-full h-9 rounded-[3px] bg-[#141518] px-3 text-[12px] font-mono-tech text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50 disabled:text-white/60"
                  />
                </div>

                <div>
                  <label htmlFor="ai-api-key" className="cf-label block mb-1.5">
                    {aiProvider === 'ollama'
                      ? 'OLLAMA URL (OPTIONAL)'
                      : aiProvider === 'local'
                      ? 'API KEY (NOT REQUIRED OFFLINE)'
                      : 'API KEY (SAVED LOCALLY)'}
                  </label>
                  {aiProvider === 'ollama' || aiProvider === 'custom' ? (
                    <input
                      id="ai-api-key"
                      type="password"
                      value={aiProvider === 'ollama' ? aiBaseUrl : aiApiKey}
                      onChange={(e) =>
                        aiProvider === 'ollama'
                          ? setAiBaseUrl(e.target.value)
                          : setAiApiKey(e.target.value)
                      }
                      placeholder={
                        aiProvider === 'ollama'
                          ? 'http://127.0.0.1:11434/api/chat'
                          : 'Paste your API key…'
                      }
                      className="w-full h-9 rounded-[3px] bg-[#141518] px-3 text-[12px] font-mono-tech text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                    />
                  ) : (
                    <input
                      id="ai-api-key"
                      type="password"
                      disabled={aiProvider === 'local'}
                      value={aiApiKey}
                      onChange={(e) => setAiApiKey(e.target.value)}
                      placeholder={
                        aiProvider === 'local' ? 'Runs 100% offline' : 'Paste your API key…'
                      }
                      className="w-full h-9 rounded-[3px] bg-[#141518] px-3 text-[12px] font-mono-tech text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50 disabled:bg-transparent disabled:shadow-[0_0_0_0.5px_rgba(255,255,255,0.06),inset_0_0_0_0.5px_rgba(255,255,255,0.06)] disabled:text-white/30 disabled:placeholder:text-white/30"
                    />
                  )}
                </div>
              </div>

              <div>
                <label
                  htmlFor="conversational-prompt-input"
                  className="block text-[10px] font-semibold leading-[1.2] tracking-[1.2px] text-white/45 mb-1.5"
                >
                  <span className="uppercase">CONVERSATIONAL SET DESCRIPTION</span> — crowd, vibe, genre mix, BPM, key
                </label>
                <textarea
                  id="conversational-prompt-input"
                  rows={3}
                  value={nlPrompt}
                  onChange={(e) => setNlPrompt(e.target.value)}
                  className="w-full h-[68px] rounded-[3px] bg-[#141518] p-3 text-[14px] leading-[1.21] text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50 resize-none"
                />
              </div>

              <div className="flex flex-col sm:flex-row sm:items-end gap-2.5">
                <div className="flex-1">
                  <label
                    htmlFor="target-crate-name"
                    className="cf-label block mb-1.5"
                  >
                    TARGET SERATO CRATE NAME
                  </label>
                  <input
                    id="target-crate-name"
                    type="text"
                    value={customCrateName}
                    onChange={(e) => setCustomCrateName(e.target.value)}
                    className="w-full h-10 rounded-[3px] bg-[#141518] px-3 text-[13px] text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                  />
                </div>
                <div className="flex items-center gap-2.5 shrink-0">
                  <button
                    type="button"
                    disabled={isSynthesizing}
                    onClick={() => handleSynthesizeCrate(false)}
                    className="cf-btn-pill !font-medium"
                  >
                    <Wand2 className="w-3.5 h-3.5 text-[#3FE0F0]" aria-hidden="true" />
                    <span>Preview Flow</span>
                  </button>
                  <button
                    type="button"
                    disabled={isSynthesizing}
                    onClick={() => handleSynthesizeCrate(true)}
                    className="cf-btn-primary"
                  >
                    <UploadCloud className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Export .crate to Serato</span>
                  </button>
                </div>
              </div>
            </div>

            {synthResult && (
              <div className="flex flex-col">
                <div className="pb-2 border-b border-white/[0.08] flex items-center justify-between gap-4">
                  <span className="text-[12px] text-white/55 truncate">
                    {synthResult.narrative_summary}
                  </span>
                  <span className="text-[10px] font-mono-tech font-medium uppercase tracking-[1px] text-[#3FE0F0] whitespace-pre shrink-0">
                    {`ARC  ${synthResult.parsed_prompt.energy_arc.toUpperCase()}`}
                  </span>
                </div>

                <ol className="divide-y divide-white/[0.05]">
                  {synthResult.tracks.map((item) => (
                    <li
                      key={`${item.position}-${item.track.id}`}
                      onContextMenu={(e) => openTrackContextMenu(e, item.track)}
                      className="h-14 px-2 flex items-center justify-between gap-4 hover:bg-white/[0.03] transition-colors"
                    >
                      <div className="flex items-center gap-4 min-w-0">
                        <span className="font-mono-tech text-[11px] text-white/40 w-4 shrink-0">
                          {item.position}
                        </span>
                        <button
                          type="button"
                          onClick={() => togglePlayTrack(item.track)}
                          aria-label={
                            playingTrack?.id === item.track.id && isPlaying
                              ? `Pause ${item.track.title}`
                              : `Play ${item.track.title}`
                          }
                          className={`w-8 h-8 rounded-full flex items-center justify-center shrink-0 transition-colors ${
                            playingTrack?.id === item.track.id && isPlaying
                              ? 'bg-[#3FE0F0] text-[#050506]'
                              : 'cf-ring-strong text-white hover:bg-white/[0.08]'
                          }`}
                        >
                          {playingTrack?.id === item.track.id && isPlaying ? (
                            <Pause className="w-3 h-3 fill-current" aria-hidden="true" />
                          ) : (
                            <Play className="w-3 h-3 fill-current ml-0.5" aria-hidden="true" />
                          )}
                        </button>
                        <div className="min-w-0 flex flex-col gap-[3px]">
                          <div
                            className={`text-[14px] font-medium leading-[1.21] truncate ${
                              playingTrack?.id === item.track.id ? 'text-[#3FE0F0]' : 'text-white'
                            }`}
                          >
                            {item.track.title}
                          </div>
                          <div className="text-[12px] leading-[1.25] text-white/50 truncate">
                            {item.track.artist} · {item.transition_from_prev}
                          </div>
                        </div>
                      </div>
                      <div className="flex items-center gap-4 shrink-0">
                        <span className="text-[12px] text-white/60">
                          {item.track.genre} / {item.track.subgenre}
                        </span>
                        <span className="w-14 font-mono-tech text-[12px] text-white/75 text-right">
                          {item.track.bpm?.toFixed(1)}
                        </span>
                        <span className="w-8 font-mono-tech text-[12px] text-white/75 text-right">
                          {item.track.camelot_code}
                        </span>
                        {item.track.source_type === 'local' && (
                          <button
                            type="button"
                            onClick={() => void handleRevealInFinder(item.track)}
                            title={`Show ${item.track.title} in Finder`}
                            aria-label={`Show ${item.track.title} in Finder`}
                            className="text-white/30 hover:text-white transition-colors"
                          >
                            <Folder className="w-3.5 h-3.5" aria-hidden="true" />
                          </button>
                        )}
                      </div>
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </div>
        )}

        {/* VIEW 3: INGEST & ROUTE (Sprint 3 Deterministic Dropzone) */}
        {activeView === 'ingest' && (
          <div className="flex-1 px-8 lg:px-[160px] pt-10 pb-8 flex flex-col gap-7 max-w-[1440px] w-full mx-auto">
            <header className="flex items-end justify-between gap-4">
              <div>
                <h1 className="text-[40px] font-bold leading-[1.2] tracking-[-1.4px] text-white">
                  Ingest &amp; Route Audio
                </h1>
                <p className="text-[13px] text-white/55 mt-2">
                  Routes files to ~/Music/DJ Library/[Genre]/[Sub-Genre]/ and builds dual .m3u8 and .crate files
                </p>
              </div>
              <button
                type="button"
                onClick={() => setActiveView('library')}
                className="cf-btn-rect shrink-0"
              >
                Back to Library
              </button>
            </header>

            <div
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragging(true);
              }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setIsDragging(false);
                const files = Array.from(e.dataTransfer?.files || []);
                void handleMultipleFilesDropped(files);
              }}
              className={`rounded-[4px] border border-dashed py-12 px-10 flex flex-col items-center text-center gap-3.5 transition-colors ${
                isDragging
                  ? 'border-[#3FE0F0] bg-[#3FE0F0]/10'
                  : 'border-white/[0.12] bg-[#0a0b0d]'
              }`}
            >
              <UploadCloud className="w-8 h-8 text-[#3FE0F0]" aria-hidden="true" />
              <div className="text-[18px] font-semibold leading-[1.22] tracking-[-0.3px] text-white">
                Drop MP3, AIFF, WAV, or FLAC audio files here
              </div>
              <p className="text-[12px] text-white/50">
                Copies your full original audio file intact without altering audio streams or Serato GEOB markers
              </p>

              <div className="pt-0.5">
                <button
                  type="button"
                  onClick={() => void handleChooseAudioFiles()}
                  className="cf-btn-primary cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Choose Audio Files from Mac…</span>
                </button>
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept=".mp3,.aiff,.aif,.wav,.flac,.m4a,audio/*"
                  className="hidden"
                  onChange={(e) => {
                    const files = Array.from(e.target.files || []);
                    void handleMultipleFilesDropped(files);
                    e.target.value = '';
                  }}
                />
              </div>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!customFilepath.trim()) return;
                  handleIngestTrack({ filepath: customFilepath.trim() });
                  setCustomFilepath('');
                }}
                className="mt-1 w-full max-w-[560px] flex items-center gap-2"
              >
                <input
                  type="text"
                  value={customFilepath}
                  onChange={(e) => setCustomFilepath(e.target.value)}
                  placeholder="Or paste a local macOS path (e.g. ~/Downloads/03 How…)"
                  aria-label="Local macOS audio file path"
                  className="flex-1 h-[38px] rounded-[3px] bg-[#141518] px-3 text-[11px] font-mono-tech text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                />
                <button
                  type="submit"
                  disabled={!customFilepath.trim()}
                  className="h-[38px] px-4 rounded-full cf-ring-strong text-[12px] font-medium text-white/80 hover:text-white hover:bg-white/[0.06] disabled:text-white/45 transition-colors shrink-0"
                >
                  Route File
                </button>
              </form>
            </div>

            {batchProgress && (
              <div className="rounded-[4px] bg-[#0c0d0f] cf-ring-soft p-4 font-mono-tech text-xs space-y-2.5 animate-pulse">
                <div className="flex items-center justify-between text-white/65">
                  <span className="font-semibold text-white flex items-center gap-2">
                    <RefreshCw className="w-3.5 h-3.5 animate-spin text-[#3FE0F0]" />
                    <span>Ingesting Batch: {batchProgress.current} / {batchProgress.total} tracks</span>
                  </span>
                  <span className="text-[#3FE0F0] font-bold font-mono-tech">
                    {Math.round((batchProgress.current / batchProgress.total) * 100)}%
                  </span>
                </div>
                <div className="w-full bg-white/15 rounded-full h-1.5 overflow-hidden">
                  <div
                    className="bg-[#3FE0F0] h-1.5 rounded-full transition-all duration-200"
                    style={{ width: `${(batchProgress.current / batchProgress.total) * 100}%` }}
                  />
                </div>
                <div className="text-[11px] text-white/50 truncate">
                  Processing: <span className="text-white/80 font-medium">{batchProgress.filename}</span>
                </div>
              </div>
            )}

            {lastIngested && (
              <div className="rounded-[4px] cf-ring-soft px-5 py-[18px] flex flex-col gap-2">
                <div className="flex items-center justify-between gap-4">
                  <span className="flex items-center gap-2 text-[12px] font-semibold text-white">
                    <CheckCircle2 className="w-3.5 h-3.5 text-[#3FE0F0]" aria-hidden="true" />
                    <span>Last routed track · {ingestStage}/5 stages verified</span>
                  </span>
                  {lastIngested.track && (
                    <button
                      type="button"
                      onClick={() => openTagReviewDrawer(lastIngested.track!)}
                      className="text-[12px] font-medium underline text-[#3FE0F0] hover:text-white transition-colors shrink-0"
                    >
                      {lastIngested.track.genre ? 'Override Sub-Genre' : 'Set Genre & Build Crate'}
                    </button>
                  )}
                </div>
                <div className="text-[11px] font-mono-tech text-white/50 truncate whitespace-pre">
                  {`FILE   ${lastIngested.routed_path}`}
                </div>
                {lastIngested.subgenre_crate ? (
                  <div className="text-[11px] font-mono-tech text-white/50 truncate whitespace-pre">
                    {`CRATE  ${lastIngested.subgenre_crate}`}
                  </div>
                ) : (
                  <div className="text-[11px] font-mono-tech text-[#3FE0F0] truncate">
                    Status: Untagged — Staged in _Unassigned until genre is assigned
                  </div>
                )}
              </div>
            )}

            {queueTracks.length > 0 && (
              <div className="rounded-[4px] bg-[#0c0d0f] cf-ring-soft p-4 flex items-center justify-between gap-4">
                <div className="flex items-center gap-3">
                  <div className="w-9 h-9 rounded-[4px] bg-[#141518] flex items-center justify-center text-[#3FE0F0] shrink-0">
                    <Clock className="w-4 h-4" />
                  </div>
                  <div>
                    <div className="text-[12px] font-semibold text-white">
                      {queueTracks.length} tracks waiting in Queue
                    </div>
                    <div className="text-[11px] text-white/50">
                      These tracks need genre &amp; sub-genre assigned to build their Serato subcrates.
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setLibraryTab('queue');
                    setActiveView('library');
                  }}
                  className="cf-btn-primary !h-9 !text-xs shrink-0"
                >
                  <span>Open Queue to Tag</span>
                  <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>
            )}
          </div>
        )}

        {/* VIEW 4: STREAMING SYNC (Live Serato Streaming Playlists & Track Browser across TIDAL, Beatport, Beatsource, SoundCloud) */}
        {activeView === 'streaming' && (
          <div className="flex-1 flex flex-col bg-[#050506] px-8 pt-8 pb-6">
            <div className="max-w-[1440px] w-full mx-auto flex-1 flex flex-col gap-[22px]">
              {/* Hero Header */}
              <div className="flex flex-wrap items-end gap-7">
                <div className="w-[176px] h-[176px] select-none shrink-0 bg-[linear-gradient(135deg,#16232b_0%,#08090b_100%)] flex flex-col items-center justify-center gap-2.5">
                  <Cloud className="w-11 h-11 text-[#3FE0F0]" aria-hidden="true" />
                  <span className="text-[11px] font-bold uppercase tracking-[3px] text-white">
                    {streamServices.find((s) => s.provider === streamProvider)?.label ||
                      streamProvider.toUpperCase()}
                  </span>
                </div>

                <div className="min-w-0 flex-1 flex flex-col gap-2.5">
                  <div className="text-[10px] font-semibold uppercase tracking-[2px] text-white/50">
                    STREAMING
                  </div>
                  <h1 className="text-[48px] font-bold leading-[1.21] tracking-[-1.8px] text-white">
                    Serato Streaming Services
                  </h1>
                  <p className="text-[13px] text-white/55 max-w-3xl">
                    Browse saved playlists from TIDAL, Beatport, Beatsource &amp; SoundCloud in Serato — preview audio, update Genre / Sub-Genre, and build Serato crates &amp; subcrates
                  </p>
                  <div className="flex flex-wrap items-center gap-3.5">
                    <span className="text-[12px] font-medium text-white/70 whitespace-pre">
                      {`${streamBrowserTracks.length.toLocaleString()} tracks   ·   ${streamPlaylists.length} playlists`}
                    </span>
                    <span className="text-[10px] font-mono-tech font-medium uppercase tracking-[1px] text-[#3FE0F0] select-none">
                      MAX · SERATO SYNC
                    </span>
                  </div>
                </div>
              </div>

              {/* Hero Action Row */}
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-2.5">
                  <button
                    type="button"
                    disabled={paginatedStreamTracks.length === 0}
                    onClick={() =>
                      handleHeroPlay(paginatedStreamTracks.map((item) => streamingTrackToRecord(item)))
                    }
                    className="cf-btn-primary !px-[22px] disabled:cursor-not-allowed"
                  >
                    {playingTrack &&
                    isPlaying &&
                    paginatedStreamTracks.some((it) => playingTrack.filepath === it.portable_id) ? (
                      <>
                        <Pause className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                        <span>Pause</span>
                      </>
                    ) : (
                      <>
                        <Play className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                        <span>Play</span>
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    disabled={paginatedStreamTracks.length === 0}
                    onClick={() =>
                      handleShufflePlay(paginatedStreamTracks.map((item) => streamingTrackToRecord(item)))
                    }
                    className="cf-btn-pill !px-[18px] disabled:cursor-not-allowed"
                  >
                    <Shuffle className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Shuffle</span>
                  </button>
                  {renderAutoAdvanceToggle('hero')}
                </div>

                {/* Inline Icon + Label Actions */}
                <div className="flex flex-wrap items-center gap-6">
                  <button
                    type="button"
                    disabled={isLoadingStreamBrowser}
                    onClick={() => void loadStreamingBrowser()}
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors disabled:opacity-45"
                  >
                    <RefreshCw
                      className={`w-4 h-4 ${isLoadingStreamBrowser ? 'animate-spin text-[#3FE0F0]' : 'text-white/40'}`}
                      aria-hidden="true"
                    />
                    <span>Refresh</span>
                  </button>
                  <button
                    type="button"
                    disabled={isSyncingStreaming || streamBrowserTracks.length === 0}
                    onClick={() => {
                      if (streamSelectedCount > 0) {
                        void handleOpenBatchSmartSuggest('streaming');
                      } else {
                        triggerToast('Select one or more streaming tracks below to run Smart Suggest.');
                      }
                    }}
                    title={
                      streamSelectedCount > 0
                        ? `Smart Suggest for ${streamSelectedCount} selected tracks`
                        : 'Select tracks below to run Smart Suggest'
                    }
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors disabled:opacity-45"
                  >
                    <Sparkles className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>Suggest</span>
                  </button>
                  <button
                    type="button"
                    disabled={isSyncingStreaming || streamBrowserTracks.length === 0}
                    onClick={() => void handleBatchTagStreamingTracks()}
                    title={
                      streamSelectedCount > 0
                        ? `Tag & Crate Selected (${streamSelectedCount})`
                        : `Tag & Crate Current Page (${paginatedStreamTracks.length})`
                    }
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors disabled:opacity-45"
                  >
                    <Cloud className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>
                      {isSyncingStreaming
                        ? 'Syncing…'
                        : streamSelectedCount > 0
                        ? `Sync (${streamSelectedCount})`
                        : `Sync (${paginatedStreamTracks.length})`}
                    </span>
                  </button>
                </div>
              </div>

              {/* Serato Streaming Service Selector Cards (5-Column Hairline Grid) */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-px bg-white/[0.06]">
                {(streamServices.length > 0
                  ? streamServices
                  : ([
                      {
                        provider: 'tidal',
                        label: 'TIDAL',
                        connected: true,
                        track_count: 10125,
                        playlist_count: 146,
                        sqlite_path: '',
                      },
                      {
                        provider: 'apple_music',
                        label: 'Apple Music',
                        connected: false,
                        track_count: 0,
                        playlist_count: 0,
                        sqlite_path: '',
                      },
                      {
                        provider: 'beatport',
                        label: 'Beatport',
                        connected: true,
                        track_count: 67194,
                        playlist_count: 1473,
                        sqlite_path: '',
                      },
                      {
                        provider: 'beatsource',
                        label: 'Beatsource',
                        connected: true,
                        track_count: 19699,
                        playlist_count: 273,
                        sqlite_path: '',
                      },
                      {
                        provider: 'soundcloud',
                        label: 'SoundCloud',
                        connected: false,
                        track_count: 0,
                        playlist_count: 0,
                        sqlite_path: '',
                      },
                    ] as StreamingServiceInfo[])
                ).map((svc) => {
                  const isSelected = streamProvider === svc.provider;
                  return (
                    <button
                      key={svc.provider}
                      type="button"
                      onClick={() => {
                        setStreamProvider(svc.provider);
                        setSelectedStreamPlaylistId(null);
                        void loadStreamingBrowser(svc.provider, null, streamSearchQuery);
                      }}
                      className={`relative p-4 text-left flex flex-col gap-1.5 transition-colors ${
                        isSelected
                          ? 'bg-[#101215]'
                          : 'bg-[#0a0b0d] hover:bg-[#0e1013]'
                      }`}
                    >
                      {isSelected && (
                        <span className="absolute inset-x-0 bottom-0 h-[2px] bg-[#3FE0F0]" />
                      )}
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`text-[14px] font-semibold truncate ${
                            svc.connected ? 'text-white' : 'text-white/55'
                          }`}
                        >
                          {svc.label}
                        </span>
                        {svc.connected ? (
                          <span className="w-1.5 h-1.5 rounded-full bg-[#3FE0F0] shrink-0" />
                        ) : (
                          <span className="w-1.5 h-1.5 rounded-full border border-white/30 shrink-0" />
                        )}
                      </div>
                      <div className="font-mono-tech text-[11px] text-white/45 truncate">
                        {svc.connected
                          ? `${svc.track_count.toLocaleString()} tracks · ${svc.playlist_count.toLocaleString()} pls`
                          : 'Serato streaming only'}
                      </div>
                      <div
                        className={`text-[11px] truncate ${
                          svc.connected ? 'text-white/50' : 'text-white/35'
                        }`}
                      >
                        {svc.connected ? 'Serato connected' : 'Not connected'}
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Playlist Picker + Search Strip */}
              <div className="rounded-[4px] bg-[#0c0d0f] cf-ring-soft p-4 flex flex-col gap-3.5">
                <div className="flex flex-wrap items-end gap-3">
                  <div className="flex-[3] min-w-[240px]">
                    <label
                      htmlFor="serato-stream-playlist"
                      className="cf-label block mb-1.5 whitespace-pre"
                    >
                      {`SAVED ${(streamServices.find((s) => s.provider === streamProvider)?.label || streamProvider).toUpperCase()} PLAYLISTS  ${streamPlaylists.length}`}
                    </label>
                    <select
                      id="serato-stream-playlist"
                      value={selectedStreamPlaylistId ?? ''}
                      onChange={(e) => {
                        const val = e.target.value ? Number(e.target.value) : null;
                        setSelectedStreamPlaylistId(val);
                        void loadStreamingBrowser(streamProvider, val, streamSearchQuery, streamGenreFilter, streamStatusFilter);
                      }}
                      className="w-full h-[34px] rounded-[3px] bg-[#141518] px-3 text-[12px] text-white focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                    >
                      <option value="" className="bg-[#0c0d0f] text-white">
                        All Saved Tracks in {streamServices.find((s) => s.provider === streamProvider)?.label || streamProvider.toUpperCase()} (Entire Library)
                      </option>
                      {streamPlaylists.map((pl) => (
                        <option key={pl.container_id} value={pl.container_id} className="bg-[#0c0d0f] text-white">
                          {pl.name} ({pl.track_count})
                        </option>
                      ))}
                    </select>
                  </div>

                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      void loadStreamingBrowser(
                        streamProvider,
                        selectedStreamPlaylistId,
                        streamSearchQuery,
                        streamGenreFilter,
                        streamStatusFilter
                      );
                    }}
                    className="flex-[4] min-w-[260px]"
                  >
                    <label
                      htmlFor="serato-stream-search"
                      className="cf-label block mb-1.5"
                    >
                      SEARCH ARTIST, TRACK TITLE, OR ALBUM
                    </label>
                    <div className="flex items-center gap-2">
                      <div className="relative flex-1">
                        <Search
                          className="w-[13px] h-[13px] text-white/30 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                          aria-hidden="true"
                        />
                        <input
                          id="serato-stream-search"
                          type="search"
                          value={streamSearchQuery}
                          onChange={(e) => setStreamSearchQuery(e.target.value)}
                          placeholder={`Filter ${streamProvider.toUpperCase()} tracks by artist or song`}
                          className="w-full h-[34px] rounded-[3px] bg-[#141518] pl-8 pr-3 text-[12px] text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                        />
                      </div>
                      <button
                        type="submit"
                        className="h-[34px] px-3.5 rounded-full bg-white hover:bg-white/90 text-[#050506] text-[12px] font-semibold whitespace-nowrap transition-colors shrink-0"
                      >
                        Search
                      </button>
                    </div>
                  </form>

                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() => {
                        const allPageSelected =
                          paginatedStreamTracks.length > 0 &&
                          paginatedStreamTracks.every((t) => selectedStreamKeys[t.cloud_id]);
                        if (allPageSelected) {
                          const next = { ...selectedStreamKeys };
                          paginatedStreamTracks.forEach((t) => {
                            delete next[t.cloud_id];
                          });
                          setSelectedStreamKeys(next);
                        } else {
                          const next = { ...selectedStreamKeys };
                          paginatedStreamTracks.forEach((t) => {
                            next[t.cloud_id] = true;
                          });
                          setSelectedStreamKeys(next);
                        }
                      }}
                      className="h-[34px] px-3.5 rounded-full cf-ring-strong text-[12px] font-medium text-white hover:bg-white/[0.06] whitespace-nowrap transition-colors"
                    >
                      {paginatedStreamTracks.length > 0 &&
                      paginatedStreamTracks.every((t) => selectedStreamKeys[t.cloud_id])
                        ? 'Deselect Page'
                        : `Select Page (${paginatedStreamTracks.length})`}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const allSelected =
                          streamBrowserTracks.length > 0 &&
                          streamBrowserTracks.every((t) => selectedStreamKeys[t.cloud_id]);
                        if (allSelected) {
                          setSelectedStreamKeys({});
                        } else {
                          const next: Record<string, boolean> = {};
                          streamBrowserTracks.forEach((t) => {
                            next[t.cloud_id] = true;
                          });
                          setSelectedStreamKeys(next);
                        }
                      }}
                      className="h-[34px] px-3.5 rounded-full cf-ring-strong text-[12px] font-medium text-white hover:bg-white/[0.06] whitespace-nowrap transition-colors"
                    >
                      {streamBrowserTracks.length > 0 &&
                      streamBrowserTracks.every((t) => selectedStreamKeys[t.cloud_id])
                        ? 'Deselect All'
                        : `Select All (${streamBrowserTracks.length.toLocaleString()})`}
                    </button>
                  </div>
                </div>

                {/* Status & Genre Filtering Row */}
                <div className="flex flex-wrap items-center gap-5 overflow-x-auto no-scrollbar">
                  <div className="flex items-center gap-[18px] shrink-0 whitespace-nowrap">
                    <span className="cf-label">STATUS</span>
                    {[
                      { id: 'all', label: 'All Streaming' },
                      { id: 'unlabeled', label: 'Needs Tagging' },
                      { id: 'labeled', label: 'Already Labeled' },
                    ].map((st) => (
                      <button
                        key={st.id}
                        type="button"
                        onClick={() => {
                          const s = st.id as 'all' | 'labeled' | 'unlabeled';
                          setStreamStatusFilter(s);
                          void loadStreamingBrowser(
                            streamProvider,
                            selectedStreamPlaylistId,
                            streamSearchQuery,
                            streamGenreFilter,
                            s
                          );
                        }}
                        className={`relative pb-1 text-[12px] whitespace-nowrap shrink-0 transition-colors ${
                          streamStatusFilter === st.id
                            ? 'text-white font-semibold'
                            : 'text-white/50 hover:text-white font-medium'
                        }`}
                      >
                        <span>{st.label}</span>
                        {streamStatusFilter === st.id && (
                          <span className="absolute inset-x-0 bottom-0 h-[2px] bg-white" />
                        )}
                      </button>
                    ))}
                  </div>

                  <div className="flex items-center gap-2 shrink-0 whitespace-nowrap">
                    <span className="cf-label">GENRE</span>
                    <select
                      id="serato-stream-genre-filter"
                      value={streamGenreFilter}
                      onChange={(e) => {
                        const g = e.target.value;
                        setStreamGenreFilter(g);
                        void loadStreamingBrowser(
                          streamProvider,
                          selectedStreamPlaylistId,
                          streamSearchQuery,
                          g,
                          streamStatusFilter
                        );
                      }}
                      className="h-7 max-w-[170px] truncate rounded-[4px] bg-transparent cf-ring px-2.5 text-[12px] text-white/80 focus:outline-none"
                    >
                      <option value="all" className="bg-[#0c0d0f] text-white">All Genres</option>
                      {sortedGenreNames.map((g) => (
                        <option key={g} value={g} className="bg-[#0c0d0f] text-white">
                          {g}
                        </option>
                      ))}
                    </select>
                  </div>

                  <span className="text-[11px] text-white/35 whitespace-nowrap">
                    Filter by genre or tagging status across Serato streaming catalog
                  </span>
                </div>
              </div>

              {/* Pagination & Track Count Banner */}
              <div className="flex flex-wrap items-center justify-between gap-3 text-[12px] text-white/60">
                <div>
                  Showing{' '}
                  {streamBrowserTracks.length === 0
                    ? 0
                    : ((streamPage - 1) * streamPageSize + 1).toLocaleString()}
                  –
                  {Math.min(
                    streamPage * streamPageSize,
                    streamBrowserTracks.length
                  ).toLocaleString()}{' '}
                  of {streamBrowserTracks.length.toLocaleString()} tracks
                  {selectedStreamPlaylistId ? ' in playlist' : ' across entire library'}
                  {streamSelectedCount > 0 && (
                    <span className="ml-2 text-[#3FE0F0] font-medium">
                      ({streamSelectedCount.toLocaleString()} selected)
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-white/45">Per page</span>
                  <select
                    value={streamPageSize}
                    onChange={(e) => {
                      setStreamPageSize(Number(e.target.value));
                      setStreamPage(1);
                    }}
                    aria-label="Tracks per page"
                    className="h-7 rounded-[4px] bg-transparent cf-ring px-2.5 text-[11px] font-mono-tech text-white focus:outline-none"
                  >
                    <option value={100} className="bg-[#0c0d0f] text-white">100</option>
                    <option value={250} className="bg-[#0c0d0f] text-white">250</option>
                    <option value={500} className="bg-[#0c0d0f] text-white">500</option>
                    <option value={1000} className="bg-[#0c0d0f] text-white">1000</option>
                    <option value={15000} className="bg-[#0c0d0f] text-white">All</option>
                  </select>

                  <button
                    type="button"
                    disabled={streamPage <= 1}
                    onClick={() => setStreamPage((p) => Math.max(1, p - 1))}
                    className="h-7 px-2.5 rounded-[4px] text-[12px] text-white/60 hover:text-white disabled:text-white/30 transition-colors"
                  >
                    Prev
                  </button>
                  <select
                    aria-label="Select page"
                    value={streamPage}
                    onChange={(e) => setStreamPage(Number(e.target.value))}
                    className="h-7 rounded-[4px] bg-transparent cf-ring px-2.5 text-[12px] text-white focus:outline-none cursor-pointer"
                  >
                    {Array.from({ length: totalStreamPages }, (_, i) => i + 1).map((pg) => (
                      <option key={pg} value={pg} className="bg-[#0c0d0f] text-white">
                        Page {pg} of {totalStreamPages}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    disabled={streamPage >= totalStreamPages}
                    onClick={() => setStreamPage((p) => Math.min(totalStreamPages, p + 1))}
                    className="h-7 px-3 rounded-full cf-ring-strong text-[12px] font-medium text-white hover:bg-white/[0.06] disabled:opacity-40 transition-colors"
                  >
                    Next
                  </button>
                </div>
              </div>

              {/* Streaming Batch Selection Bar */}
              {streamSelectedCount > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 rounded-[4px] bg-[#0c0d0f] cf-ring-soft">
                  <div className="flex items-center gap-3">
                    <span className="text-[12px] font-semibold text-white font-mono-tech">
                      {streamSelectedCount} streaming {streamSelectedCount === 1 ? 'track' : 'tracks'} selected
                    </span>
                    <button
                      type="button"
                      onClick={() => setSelectedStreamKeys({})}
                      className="text-[12px] text-white/65 hover:text-white underline transition-colors"
                    >
                      Clear Selection
                    </button>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void handleOpenBatchSmartSuggest('streaming')}
                      title="Analyze each selected streaming track by vibe, groove & playlists"
                      className="h-8 px-3.5 rounded-full cf-ring-strong text-white hover:bg-white/[0.06] text-[12px] font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
                    >
                      <Sparkles className="w-3.5 h-3.5 text-[#3FE0F0]" />
                      <span>Suggest Each ({streamSelectedCount})</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => openBatchLabelModal('streaming')}
                      className="h-8 px-4 rounded-full bg-white hover:bg-white/90 text-[#050506] text-[12px] font-semibold inline-flex items-center gap-1.5 transition-colors cursor-pointer"
                    >
                      <SlidersHorizontal className="w-3.5 h-3.5" />
                      <span>Label Selected ({streamSelectedCount})</span>
                    </button>
                  </div>
                </div>
              )}

              {/* Borderless Streaming Track Browser Table */}
              <div
                tabIndex={0}
                role="region"
                aria-label="Serato Streaming Playlist Tracks"
                className="table-wrapper flex-1"
              >
                <table className="text-left text-xs w-full">
                  <thead className="bg-[#050506]/95 backdrop-blur-md text-white/40 uppercase tracking-[1.2px] text-[10px] font-semibold border-b border-white/[0.06]">
                    <tr>
                      <th scope="col" className="h-8 px-2 w-12 font-semibold select-none whitespace-nowrap">
                        <div className="flex items-center gap-2.5">
                          <input
                            type="checkbox"
                            checked={isAllStreamPageSelected}
                            onChange={(e) => {
                              if (e.target.checked) {
                                const next = { ...selectedStreamKeys };
                                paginatedStreamTracks.forEach((t) => {
                                  next[t.cloud_id] = true;
                                });
                                setSelectedStreamKeys(next);
                              } else {
                                const next = { ...selectedStreamKeys };
                                paginatedStreamTracks.forEach((t) => {
                                  delete next[t.cloud_id];
                                });
                                setSelectedStreamKeys(next);
                              }
                            }}
                            aria-label="Select all tracks on page"
                            className="rounded-[3px] border-white/30 bg-transparent text-[#3FE0F0] focus:ring-0 focus:ring-offset-0 cursor-pointer w-3.5 h-3.5 accent-[#3FE0F0]"
                          />
                          <span>#</span>
                        </div>
                      </th>
                      <th scope="col" className="h-8 pr-2 font-semibold whitespace-nowrap">
                        Title
                      </th>
                      <th scope="col" className="h-8 px-2 font-semibold whitespace-nowrap">
                        Artist
                      </th>
                      <th scope="col" className="h-8 px-2 font-semibold whitespace-nowrap">
                        BPM / Key
                      </th>
                      <th scope="col" className="h-8 px-2 font-semibold whitespace-nowrap">
                        Primary Genre
                      </th>
                      <th
                        scope="col"
                        title="Sub-Genre (Writes [Genre] / [Sub-Genre])"
                        className="h-8 px-2 font-semibold whitespace-nowrap"
                      >
                        Sub-Genre
                      </th>
                      <th scope="col" className="h-8 pl-1.5 pr-2 text-right font-semibold whitespace-nowrap">
                        Serato Action
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {paginatedStreamTracks.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="py-12 text-center text-white/50 text-xs">
                          {isLoadingStreamBrowser
                            ? `Reading ${streamProvider.toUpperCase()} library from Serato DJ Pro…`
                            : streamProvider === 'apple_music'
                            ? 'Apple Music streaming is not connected in Serato DJ Pro. To browse Apple Music tracks here, sign in to Apple Music in Serato DJ Pro preferences (Serato streaming only — local or macOS Music.app files are excluded).'
                            : `No tracks found for ${streamProvider.toUpperCase()}. Make sure you have logged into ${streamProvider.toUpperCase()} inside Serato DJ Pro.`}
                        </td>
                      </tr>
                    ) : (
                      paginatedStreamTracks.map((item, idx) => {
                        const rowKey = item.cloud_id;
                        const rawDraft = streamDraftTags[rowKey] || {
                          genre: item.proposed_genre,
                          subgenre: item.proposed_subgenre,
                        };
                        const draft = normalizeLegacyGenrePair(rawDraft.genre, rawDraft.subgenre, genreTaxonomy);
                        const isRowLoaded = playingTrack?.filepath === item.portable_id;
                        const isRowPlaying = isRowLoaded && isPlaying;
                        const isChecked = Boolean(selectedStreamKeys[rowKey]);
                        const srcMeta = getTrackSourceMeta('streaming', item.cloud_id);
                        const coverGrad = getCoverGradient(`${draft.genre}-${item.artist}-${item.title}`);
                        const coverMono = getCoverMonogram(item.title, item.artist);
                        const rowNumber = (streamPage - 1) * streamPageSize + idx + 1;

                        return (
                          <tr
                            key={rowKey}
                            className={`h-[60px] hover:bg-white/[0.03] transition-colors group ${
                              isRowLoaded || isChecked ? 'bg-white/[0.04]' : ''
                            }`}
                          >
                            <td className="px-2 w-12 select-none whitespace-nowrap align-middle">
                              <div className="flex items-center gap-2.5">
                                <input
                                  type="checkbox"
                                  checked={isChecked}
                                  onChange={(e) =>
                                    setSelectedStreamKeys((prev) => ({
                                      ...prev,
                                      [rowKey]: e.target.checked,
                                    }))
                                  }
                                  aria-label={`Select ${item.title}`}
                                  className="rounded-[3px] border-white/25 bg-transparent text-[#3FE0F0] focus:ring-0 focus:ring-offset-0 cursor-pointer w-3.5 h-3.5 accent-[#3FE0F0]"
                                />
                                <span
                                  className={`font-mono-tech text-[11px] w-5 select-none ${
                                    isRowLoaded ? 'text-[#3FE0F0] font-semibold' : 'text-white/40'
                                  }`}
                                >
                                  {isRowLoaded ? (
                                    <Volume2
                                      className={`w-3.5 h-3.5 text-[#3FE0F0] ${isRowPlaying ? 'animate-pulse' : ''}`}
                                      aria-label="Currently playing"
                                    />
                                  ) : (
                                    rowNumber
                                  )}
                                </span>
                              </div>
                            </td>
                            <th
                              scope="row"
                              className="pr-2 font-normal text-left whitespace-nowrap align-middle"
                            >
                              <div className="flex items-center gap-2.5 min-w-0">
                                <div
                                  className={`relative w-10 h-10 overflow-hidden shrink-0 bg-gradient-to-br ${coverGrad} flex items-center justify-center cursor-pointer select-none`}
                                >
                                  <span className="text-[11px] font-bold text-white/70 cursor-pointer select-none pointer-events-none">
                                    {coverMono}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => togglePlayStreamingCandidate(item)}
                                    aria-label={
                                      isRowPlaying
                                        ? `Pause preview for ${item.title}`
                                        : `Listen to 30-second preview for ${item.title}`
                                    }
                                    title="Listen to 30-second audio preview in app"
                                    className={`absolute inset-0 flex items-center justify-center transition-opacity cursor-pointer select-none ${
                                      isRowPlaying
                                        ? 'bg-black/65 opacity-100 text-[#3FE0F0]'
                                        : 'bg-black/70 opacity-0 group-hover:opacity-100 focus:opacity-100 text-white'
                                    }`}
                                  >
                                    {isRowPlaying ? (
                                      <Pause className="w-4 h-4 fill-current" aria-hidden="true" />
                                    ) : (
                                      <Play className="w-4 h-4 fill-current ml-0.5" aria-hidden="true" />
                                    )}
                                  </button>
                                </div>
                                <div className="flex items-center gap-1.5 min-w-0 whitespace-nowrap">
                                  <span
                                    title={item.title}
                                    className={`text-[13px] truncate max-w-[140px] ${
                                      isRowLoaded ? 'font-semibold text-[#3FE0F0]' : 'font-medium text-white'
                                    }`}
                                  >
                                    {item.title}
                                  </span>
                                  <span
                                    title={srcMeta.label}
                                    className="text-[9px] font-mono-tech font-bold text-white/40 shrink-0 select-none"
                                  >
                                    {srcMeta.code}
                                  </span>
                                  {item.already_imported ? (
                                    <span className="text-[8.5px] font-mono-tech uppercase tracking-[0.5px] text-[#3FE0F0] shrink-0 select-none">
                                      IN CRATEFORGE
                                    </span>
                                  ) : (
                                    <span className="text-[8.5px] font-mono-tech uppercase tracking-[0.5px] text-white/40 shrink-0 select-none">
                                      NEEDS TAGGING
                                    </span>
                                  )}
                                </div>
                              </div>
                            </th>
                            <td
                              title={
                                item.current_serato_genre
                                  ? `${item.artist} · Serato: ${item.current_serato_genre}`
                                  : item.artist
                              }
                              className="px-2 text-[13px] text-white/65 max-w-[115px] truncate whitespace-nowrap align-middle"
                            >
                              {item.artist}
                            </td>
                            <td className="px-2 font-mono-tech text-[12px] text-white/75 whitespace-nowrap align-middle">
                              <span>{item.bpm ? `${item.bpm.toFixed(1)}` : '—'}</span>
                              <span className="text-white/30 mx-1">·</span>
                              <span>{item.camelot_code || item.musical_key || '—'}</span>
                            </td>
                            <td className="px-2 whitespace-nowrap">
                              <select
                                aria-label={`Primary genre for ${item.title}`}
                                value={draft.genre}
                                onChange={(e) => {
                                  const newGenre = e.target.value;
                                  const defaultSub =
                                    (genreTaxonomy[newGenre] || REFERENCE_GENRE_TAXONOMY[newGenre] || [])[0] || '';
                                  setStreamDraftTags((prev) => ({
                                    ...prev,
                                    [rowKey]: { genre: newGenre, subgenre: defaultSub },
                                  }));
                                }}
                                className="w-[112px] max-w-[112px] h-7 truncate rounded-[4px] bg-[#141518] px-2 text-[12px] text-white/90 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                              >
                                {sortedGenreNames.length === 0 && !draft.genre && (
                                  <option value="" className="bg-[#0c0d0f] text-white/50">
                                    No genres
                                  </option>
                                )}
                                {draft.genre && !sortedGenreNames.includes(draft.genre) && (
                                  <option value={draft.genre} className="bg-[#0c0d0f] text-white">
                                    {draft.genre}
                                  </option>
                                )}
                                {sortedGenreNames.map((g) => (
                                  <option key={g} value={g} className="bg-[#0c0d0f] text-white">
                                    {g}
                                  </option>
                                ))}
                              </select>
                            </td>
                            <td className="px-2 whitespace-nowrap">
                              <select
                                aria-label={`Sub-genre for ${item.title}`}
                                value={draft.subgenre}
                                onChange={(e) => {
                                  const newSub = e.target.value;
                                  setStreamDraftTags((prev) => ({
                                    ...prev,
                                    [rowKey]: { genre: draft.genre, subgenre: newSub },
                                  }));
                                }}
                                className="w-[126px] max-w-[126px] h-7 truncate rounded-[4px] bg-[#141518] px-2 text-[12px] text-white/90 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                              >
                                {(() => {
                                  const subOpts = sortSubs(
                                    genreTaxonomy[draft.genre] || REFERENCE_GENRE_TAXONOMY[draft.genre] || []
                                  );
                                  const mergedOpts =
                                    draft.subgenre && !subOpts.includes(draft.subgenre)
                                      ? sortSubs([...subOpts, draft.subgenre])
                                      : subOpts;
                                  if (mergedOpts.length === 0) {
                                    return (
                                      <option value="" className="bg-[#0c0d0f] text-white/50">
                                        —
                                      </option>
                                    );
                                  }
                                  return mergedOpts.map((sg) => (
                                    <option key={sg} value={sg} className="bg-[#0c0d0f] text-white">
                                      {sg}
                                    </option>
                                  ));
                                })()}
                              </select>
                            </td>
                            <td className="pl-1.5 pr-2 text-right whitespace-nowrap">
                              <div className="inline-flex items-center justify-end gap-1.5">
                                <button
                                  type="button"
                                  disabled={isSyncingStreaming || suggestingStreamKey === rowKey}
                                  onClick={() => void handleSuggestStreamingTrack(item)}
                                  title="Suggest genre & sub-genre from track vibe, groove & playlists"
                                  className="h-7 px-2 rounded-full cf-ring text-[11px] font-medium text-white/80 hover:text-white hover:bg-white/[0.06] transition-colors inline-flex items-center gap-1 disabled:opacity-50"
                                >
                                  <Sparkles
                                    className={`w-3 h-3 text-[#3FE0F0] ${
                                      suggestingStreamKey === rowKey ? 'animate-spin' : ''
                                    }`}
                                  />
                                  <span>{suggestingStreamKey === rowKey ? '…' : 'Suggest'}</span>
                                </button>
                                <button
                                  type="button"
                                  disabled={isSyncingStreaming}
                                  onClick={() => void handleTagSingleStreamingTrack(item)}
                                  className="h-7 px-2.5 rounded-full bg-white hover:bg-white/90 text-[#050506] text-[11px] font-semibold transition-colors disabled:opacity-50"
                                >
                                  {item.already_imported ? 'Re-Tag & Crate' : 'Tag & Crate'}
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>

              {/* Bottom Pagination Bar */}
              {totalStreamPages > 1 && (
                <div className="flex flex-wrap items-center justify-between gap-3 pt-3 pb-1 text-[12px] text-white/55">
                  <span className="font-mono-tech">
                    Page {streamPage} of {totalStreamPages} ({streamBrowserTracks.length.toLocaleString()} total tracks)
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={streamPage <= 1}
                      onClick={() => {
                        setStreamPage((p) => Math.max(1, p - 1));
                        window.scrollTo({ top: 0, behavior: 'smooth' });
                      }}
                      className="h-7 px-2.5 rounded-[4px] text-[12px] text-white/60 hover:text-white disabled:text-white/30 transition-colors"
                    >
                      Prev
                    </button>
                    <select
                      aria-label="Select page"
                      value={streamPage}
                      onChange={(e) => {
                        setStreamPage(Number(e.target.value));
                        window.scrollTo({ top: 0, behavior: 'smooth' });
                      }}
                      className="h-7 rounded-[4px] bg-transparent cf-ring px-2.5 text-[12px] text-white focus:outline-none cursor-pointer"
                    >
                      {Array.from({ length: totalStreamPages }, (_, i) => i + 1).map((pg) => (
                        <option key={pg} value={pg} className="bg-[#0c0d0f] text-white">
                          Page {pg} of {totalStreamPages}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={streamPage >= totalStreamPages}
                      onClick={() => {
                        setStreamPage((p) => Math.min(totalStreamPages, p + 1));
                        window.scrollTo({ top: 0, behavior: 'smooth' });
                      }}
                      className="h-7 px-3 rounded-full cf-ring-strong text-[12px] font-medium text-white hover:bg-white/[0.06] disabled:opacity-40 transition-colors"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {/* VIEW 5: SERATO SUBCRATE TLV INSPECTOR */}
        {activeView === 'crate_detail' && activeInspectedCrate && (
          <div className="flex-1 flex flex-col cf-hero-wash-steel px-8 pt-8 pb-6">
            <div className="max-w-[1440px] w-full mx-auto flex-1 flex flex-col gap-6">
              {/* Hero Header */}
              <div className="flex flex-wrap items-end gap-7">
                <div className="w-[176px] h-[176px] select-none shrink-0 bg-[linear-gradient(135deg,#18252e_0%,#08090b_100%)] flex flex-col items-center justify-center gap-2.5">
                  <Box className="w-11 h-11 text-[#3FE0F0]" aria-hidden="true" />
                  <span className="text-[10px] font-bold uppercase tracking-[2.5px] text-white">
                    SERATO CRATE
                  </span>
                </div>

                <div className="min-w-0 flex-1 flex flex-col gap-2.5">
                  <div className="text-[10px] font-semibold uppercase tracking-[2px] text-white/50">
                    CRATE
                  </div>
                  <h1 className="text-[56px] font-bold leading-[1.21] tracking-[-2.2px] text-white truncate">
                    {activeInspectedCrate.filename.replace(/\.crate$/, '').replace('%%', ' / ')}
                  </h1>
                  <p className="text-[11px] font-mono-tech text-white/55 truncate">
                    {activeInspectedCrate.filename} · {activeInspectedCrate.size_bytes} bytes UTF-16BE TLV
                  </p>
                  <div className="flex flex-wrap items-center gap-3.5">
                    <span className="text-[12px] font-medium text-white/70">
                      {inspectedCrateTracks.length} tracks
                      {(() => {
                        const bpms = inspectedCrateTracks
                          .map((t) => t.bpm)
                          .filter((b): b is number => typeof b === 'number' && b > 0);
                        if (bpms.length === 0) return '';
                        const avg = bpms.reduce((a, b) => a + b, 0) / bpms.length;
                        return ` · avg ${avg.toFixed(1)} BPM`;
                      })()}
                    </span>
                    <span className="text-[10px] font-mono-tech font-medium uppercase tracking-[1px] text-[#3FE0F0] select-none">
                      MAX · SERATO SYNC
                    </span>
                  </div>
                </div>
              </div>

              {/* Hero Action Row */}
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-2.5">
                  <button
                    type="button"
                    disabled={inspectedCrateTracks.length === 0}
                    onClick={() => handleHeroPlay(inspectedCrateTracks)}
                    className="cf-btn-primary !px-[22px] disabled:cursor-not-allowed"
                  >
                    {playingTrack &&
                    isPlaying &&
                    inspectedCrateTracks.some((t) => isTrackCurrentlyLoaded(t)) ? (
                      <>
                        <Pause className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                        <span>Pause</span>
                      </>
                    ) : (
                      <>
                        <Play className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                        <span>Play</span>
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    disabled={inspectedCrateTracks.length === 0}
                    onClick={() => handleShufflePlay(inspectedCrateTracks)}
                    className="cf-btn-pill !px-[18px] disabled:cursor-not-allowed"
                  >
                    <Shuffle className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Shuffle</span>
                  </button>
                  {renderAutoAdvanceToggle('hero')}
                </div>

                {/* Inline Actions + Crate Switcher */}
                <div className="flex flex-wrap items-center justify-end gap-6 ml-auto">
                  <button
                    type="button"
                    onClick={() => {
                      const parts = activeInspectedCrate.filename.replace(/\.crate$/, '').split('%%');
                      const isSub = parts.length > 1;
                      setEditingTaxonomyItem({
                        type: isSub ? 'subgenre' : 'genre',
                        oldName: isSub ? parts[1] : parts[0],
                        parentGenre: isSub ? parts[0] : undefined,
                      });
                      setEditTaxonomyInput(isSub ? parts[1] : parts[0]);
                    }}
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors"
                  >
                    <Pencil className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>Rename</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveView('library')}
                    className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/60 hover:text-white transition-colors"
                  >
                    <Library className="w-4 h-4 text-white/40" aria-hidden="true" />
                    <span>Library</span>
                  </button>
                  <select
                    value={activeInspectedCrate.filename}
                    onChange={(e) => navigateTo('crate_detail', e.target.value)}
                    aria-label="Select Serato crate file"
                    className="w-auto max-w-[180px] shrink-0 h-[30px] px-3 rounded-[4px] bg-[#111214] border border-white/[0.1] text-[12px] font-medium text-white focus:outline-none focus:border-[#3FE0F0] truncate"
                  >
                    {[...seratoCrates]
                      .sort((a, b) =>
                        a.filename
                          .replace(/\.crate$/, '')
                          .replace('%%', ' / ')
                          .localeCompare(
                            b.filename.replace(/\.crate$/, '').replace('%%', ' / '),
                            undefined,
                            { sensitivity: 'base', numeric: true }
                          )
                      )
                      .map((c) => (
                        <option key={c.filename} value={c.filename} className="bg-[#0c0d0f] text-white">
                          {c.filename.replace(/\.crate$/, '').replace('%%', ' / ')} ({c.track_count})
                        </option>
                      ))}
                  </select>
                </div>
              </div>

              {inspectedCrateTracks.length === 0 ? (
                <div className="py-16 text-center cf-ring-soft rounded-[4px] bg-[#0c0d0f] p-8 space-y-3">
                  <Box className="w-10 h-10 text-white/40 mx-auto" />
                  <h3 className="text-sm font-semibold text-white/80">This crate is empty</h3>
                  <p className="text-xs text-white/50 max-w-sm mx-auto">
                    No tracks have been assigned to this subcrate yet. Ingest music or label existing tracks to populate this crate.
                  </p>
                </div>
              ) : (
                <div className="table-wrapper">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-[#050506]/95 backdrop-blur-md text-white/40 uppercase tracking-[1.2px] text-[10px] font-semibold border-b border-white/[0.06]">
                      <tr>
                        <th scope="col" className="h-8 px-3 w-12 font-semibold select-none">
                          #
                        </th>
                        <th scope="col" className="h-8 pr-3 font-semibold">
                          Title
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold">
                          Artist
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold">
                          BPM
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold">
                          Key
                        </th>
                        <th scope="col" className="h-8 px-3 font-semibold">
                          Source
                        </th>
                        <th scope="col" className="h-8 pl-2 pr-3 text-right font-semibold">
                          Actions
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {inspectedCrateTracks.map((tr, idx) => {
                        const isLoaded = isTrackCurrentlyLoaded(tr);
                        const isCurrentPlaying = isLoaded && isPlaying;
                        const srcMeta = getTrackSourceMeta(tr.source_type, tr.cloud_id);
                        const coverGrad = getCoverGradient(`${tr.genre}-${tr.artist}-${tr.title}`);
                        const coverMono = getCoverMonogram(tr.title, tr.artist);

                        return (
                          <tr
                            key={`${idx}-${tr.filepath}`}
                            onContextMenu={(e) => openTrackContextMenu(e, tr)}
                            className={`h-[60px] hover:bg-white/[0.03] transition-colors group ${
                              isLoaded ? 'bg-white/[0.04]' : ''
                            }`}
                          >
                            <td className="px-3 w-12 font-mono-tech text-[11px] select-none align-middle">
                              <div
                                className="tidal-index-swap cursor-pointer select-none"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  if (e.target === e.currentTarget) {
                                    togglePlayTrack(tr);
                                  }
                                }}
                              >
                                <span
                                  className={`tidal-index-num font-mono-tech text-[11px] select-none ${
                                    isLoaded ? 'text-[#3FE0F0] font-semibold' : 'text-white/40'
                                  }`}
                                >
                                  {isCurrentPlaying ? (
                                    <Volume2
                                      className="w-3.5 h-3.5 text-[#3FE0F0] animate-pulse"
                                      aria-label="Currently playing"
                                    />
                                  ) : (
                                    idx + 1
                                  )}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => togglePlayTrack(tr)}
                                  aria-label={isCurrentPlaying ? `Pause ${tr.title}` : `Play ${tr.title}`}
                                  className={`tidal-index-action inline-flex items-center justify-center cursor-pointer select-none ${
                                    isCurrentPlaying ? 'text-[#3FE0F0]' : 'text-white'
                                  }`}
                                >
                                  {isCurrentPlaying ? (
                                    <Pause className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                                  ) : (
                                    <Play className="w-3.5 h-3.5 fill-current ml-0.5" aria-hidden="true" />
                                  )}
                                </button>
                              </div>
                            </td>
                            <th
                              scope="row"
                              className="pr-3 font-normal text-left align-middle"
                            >
                              <div className="flex items-center gap-3 min-w-0">
                                <div
                                  className={`relative w-10 h-10 overflow-hidden shrink-0 bg-gradient-to-br ${coverGrad} flex items-center justify-center cursor-pointer select-none`}
                                >
                                  <span className="text-[11px] font-bold text-white/70 cursor-pointer select-none pointer-events-none">
                                    {coverMono}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => togglePlayTrack(tr)}
                                    aria-label={isCurrentPlaying ? `Pause ${tr.title}` : `Preview ${tr.title}`}
                                    className={`absolute inset-0 flex items-center justify-center transition-opacity cursor-pointer select-none ${
                                      isCurrentPlaying
                                        ? 'bg-black/65 opacity-100 text-[#3FE0F0]'
                                        : 'bg-black/70 opacity-0 group-hover:opacity-100 focus:opacity-100 text-white'
                                    }`}
                                  >
                                    {isCurrentPlaying ? (
                                      <Pause className="w-4 h-4 fill-current" aria-hidden="true" />
                                    ) : (
                                      <Play className="w-4 h-4 fill-current ml-0.5" aria-hidden="true" />
                                    )}
                                  </button>
                                </div>
                                <div className="min-w-0 flex items-center gap-2 max-w-[340px]">
                                  <span
                                    className={`text-[13px] truncate ${
                                      isLoaded ? 'font-semibold text-[#3FE0F0]' : 'font-medium text-white'
                                    }`}
                                  >
                                    {tr.title}
                                  </span>
                                  <span
                                    title={srcMeta.label}
                                    className="text-[9px] font-mono-tech font-bold text-white/40 shrink-0 select-none"
                                  >
                                    {srcMeta.code}
                                  </span>
                                </div>
                              </div>
                            </th>
                            <td className="px-3 text-[13px] text-white/65 max-w-[165px] truncate align-middle">
                              {tr.artist}
                            </td>
                            <td className="px-3 font-mono-tech text-[12px] whitespace-nowrap align-middle">
                              <span className={tr.bpm ? 'text-white/75' : 'text-white/30'}>
                                {tr.bpm ? `${tr.bpm.toFixed(1)}` : '—'}
                              </span>
                            </td>
                            <td className="px-3 font-mono-tech text-[12px] whitespace-nowrap align-middle">
                              <span className={tr.camelot_code || tr.musical_key ? 'text-white/75' : 'text-white/30'}>
                                {tr.camelot_code || tr.musical_key || '—'}
                              </span>
                            </td>
                            <td className="px-3 text-[11px] font-semibold uppercase tracking-[1px] text-white/50 whitespace-nowrap align-middle">
                              {srcMeta.label}
                            </td>
                            <td className="pl-2 pr-3 text-right whitespace-nowrap align-middle">
                              <div className="inline-flex items-center justify-end gap-3.5">
                                {tr.source_type === 'local' && (
                                  <button
                                    type="button"
                                    onClick={() => void handleRevealInFinder(tr)}
                                    title={`Show ${tr.title} in Finder`}
                                    aria-label={`Show ${tr.title} in Finder`}
                                    className="text-white/25 opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-white transition-all"
                                  >
                                    <Folder className="w-3.5 h-3.5" aria-hidden="true" />
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() => openTagReviewDrawer(tr)}
                                  title="Edit tags / sub-genre"
                                  aria-label={`Tag review for ${tr.title}`}
                                  className="text-white/25 hover:text-[#3FE0F0] transition-colors"
                                >
                                  <SlidersHorizontal className="w-[15px] h-[15px]" aria-hidden="true" />
                                </button>
                                <button
                                  type="button"
                                  onMouseDown={(e) => e.stopPropagation()}
                                  onClick={(e) => {
                                    if (contextMenuTrack?.id === tr.id && contextMenuTrack?.filepath === tr.filepath) {
                                      e.stopPropagation();
                                      closeTrackContextMenu();
                                    } else {
                                      openTrackContextMenu(e, tr);
                                    }
                                  }}
                                  title={`More actions for ${tr.title}`}
                                  aria-label={`More actions for ${tr.title}`}
                                  className="text-white/25 hover:text-white transition-colors"
                                >
                                  <MoreHorizontal className="w-4 h-4" aria-hidden="true" />
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        )}

        {/* VIEW 6: BACKUP & RESTORE (Phase 1: Local Snapshots, Cloud Folders, Toggleable Auto-Save & Smart Relink) */}
        {activeView === 'backup' && (
          <div className="flex-1 px-8 pt-9 pb-8 flex flex-col gap-6 max-w-[1440px] w-full mx-auto">
            <header className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <h1 className="text-[40px] font-bold leading-[1.2] tracking-[-1.4px] text-white">
                  Backup &amp; Restore
                </h1>
                <p className="text-[13px] text-white/55 mt-2">
                  Save all labels, custom genres, sub-genres, and crates into a lightweight portable{' '}
                  <code className="font-mono-tech text-white/80">.cfbackup</code> snapshot (no audio duplication).
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => void loadBackupStatus()}
                  disabled={isLoadingBackupStatus}
                  className="h-[38px] px-4 rounded-full cf-ring-strong text-[13px] font-medium text-white inline-flex items-center gap-2 hover:bg-white/[0.06] transition-colors"
                >
                  <RefreshCw
                    className={`w-3.5 h-3.5 ${isLoadingBackupStatus ? 'animate-spin' : ''}`}
                    aria-hidden="true"
                  />
                  <span>Refresh</span>
                </button>
                <button
                  type="button"
                  onClick={() => void handleCreateBackup('save_dialog')}
                  disabled={isCreatingBackup}
                  className="h-[38px] px-[18px] rounded-full bg-white hover:bg-white/90 text-[#050506] text-[13px] font-semibold inline-flex items-center gap-2 transition-colors disabled:opacity-50"
                >
                  <Download className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Save Backup File…</span>
                </button>
              </div>
            </header>

            {/* Current Library Footprint + Toggleable Auto-Save Card */}
            <section className="grid grid-cols-1 lg:grid-cols-12 gap-4">
              <div className="lg:col-span-7 rounded-[4px] bg-[#0c0d0f] cf-ring-soft p-[22px] flex flex-col gap-[18px]">
                <div className="flex items-start justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <h2 className="text-[16px] font-semibold leading-[1.19] tracking-[-0.3px] text-white">
                      Automatic Rolling Backup (Auto-Save)
                    </h2>
                    <p className="text-[12px] text-white/50 mt-1.5 leading-relaxed">
                      When on, CrateForge saves your labels, taxonomy edits, and crates after every change into rolling snapshots.
                    </p>
                  </div>

                  {/* Accessible ON/OFF Toggle Switch */}
                  <button
                    type="button"
                    role="switch"
                    aria-checked={autoSaveEnabled}
                    aria-label="Toggle Auto-Save"
                    onClick={() => void handleToggleAutoSave()}
                    className="shrink-0 flex items-center gap-2 cursor-pointer"
                  >
                    <span
                      className={`font-mono-tech text-[10px] font-bold ${
                        autoSaveEnabled ? 'text-[#3FE0F0]' : 'text-white/40'
                      }`}
                    >
                      {autoSaveEnabled ? 'ON' : 'OFF'}
                    </span>
                    <span
                      className={`relative w-9 h-5 rounded-full transition-colors ${
                        autoSaveEnabled ? 'bg-[#3FE0F0]' : 'bg-white/[0.14]'
                      }`}
                    >
                      <span
                        className={`absolute top-0.5 w-4 h-4 rounded-full transition-all ${
                          autoSaveEnabled ? 'left-[18px] bg-[#050506]' : 'left-0.5 bg-white/60'
                        }`}
                      />
                    </span>
                  </button>
                </div>

                <div className="border-t border-white/[0.06] divide-y divide-white/[0.06]">
                  <div className="py-3 flex items-center gap-3">
                    <span className="w-40 shrink-0 text-[12px] text-white/50">Auto-Save Folder</span>
                    <span className="flex-1 min-w-0 font-mono-tech text-[11px] text-white truncate">
                      {backupStatus?.config.auto_save_dir || '~/Documents/CrateForge Backups'}
                    </span>
                    <button
                      type="button"
                      onClick={() => void handleChangeAutoSaveDir()}
                      className="text-[12px] font-medium underline text-white hover:text-[#3FE0F0] shrink-0 transition-colors"
                    >
                      Change
                    </button>
                    <button
                      type="button"
                      onClick={() => void callBridge('reveal_backup_folder', {})}
                      className="text-white/40 hover:text-white shrink-0 transition-colors"
                      title="Show Backup Folder in Finder"
                      aria-label="Show Backup Folder in Finder"
                    >
                      <FolderOpen className="w-4 h-4" aria-hidden="true" />
                    </button>
                  </div>

                  <div className="py-3 flex items-center gap-3">
                    <span className="w-40 shrink-0 text-[12px] text-white/50">Cloud Auto-Mirror Folder</span>
                    <select
                      aria-label="Cloud Auto-Mirror Folder"
                      value={backupStatus?.config.cloud_mirror_dir || ''}
                      onChange={(e) => void handleSetCloudMirrorDir(e.target.value || null)}
                      className="flex-1 h-7 rounded-[4px] bg-transparent cf-ring px-2.5 text-[12px] text-white focus:outline-none"
                    >
                      <option value="" className="bg-[#0c0d0f] text-white">Off (Local folder only)</option>
                      {(backupStatus?.cloud_folders || []).map((cf) => (
                        <option key={cf.id} value={cf.root_path} className="bg-[#0c0d0f] text-white">
                          Mirror to {cf.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="py-3 flex items-center justify-between text-[11px]">
                    <span className="font-mono-tech text-white/60 whitespace-pre">
                      {`Last Auto-Save  ${
                        backupStatus?.config.last_auto_save_at
                          ? new Date(backupStatus.config.last_auto_save_at).toLocaleString()
                          : 'Not saved yet'
                      }`}
                    </span>
                    <span className="text-white/40">
                      Keeps last {backupStatus?.config.max_rolling_snapshots ?? 10} rolling saves
                    </span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleCreateBackup('auto_dir')}
                    disabled={isCreatingBackup}
                    className="h-9 px-4 rounded-full cf-ring-strong text-[12px] font-medium text-white inline-flex items-center gap-2 hover:bg-white/[0.06] transition-colors disabled:opacity-50"
                  >
                    <Archive className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Save Snapshot Now</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleCreateBackup('download')}
                    disabled={isCreatingBackup}
                    className="h-9 px-4 rounded-full cf-ring-strong text-[12px] font-medium text-white inline-flex items-center gap-2 hover:bg-white/[0.06] transition-colors disabled:opacity-50"
                  >
                    <Download className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Export JSON Copy</span>
                  </button>
                </div>
              </div>

              {/* Right Column: Detected Cloud Drive Sync + Current Snapshot Scope */}
              <div className="lg:col-span-5 rounded-[4px] bg-[#0c0d0f] cf-ring-soft p-[22px] flex flex-col justify-between gap-3.5">
                <div className="flex flex-col gap-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-[16px] font-semibold leading-[1.19] tracking-[-0.3px] text-white">
                      Cloud Drive Backup &amp; Direct Sync
                    </h2>
                    <span className="text-[9px] font-mono-tech font-medium uppercase tracking-[1px] text-[#3FE0F0] shrink-0">
                      PHASE 2 ACTIVE
                    </span>
                  </div>

                  <div className="grid grid-cols-3 gap-px bg-white/[0.07]">
                    <div className="bg-[#0c0d0f] p-3 flex flex-col gap-0.5">
                      <div className="text-[24px] font-bold leading-[1.21] tracking-[-0.8px] text-white">
                        {backupStatus?.current_summary.track_count ?? tracks.length}
                      </div>
                      <div className="text-[11px] text-white/45">Tracks</div>
                    </div>
                    <div className="bg-[#0c0d0f] p-3 flex flex-col gap-0.5">
                      <div className="text-[24px] font-bold leading-[1.21] tracking-[-0.8px] text-white">
                        {backupStatus?.current_summary.genre_count ?? Object.keys(genreTaxonomy).length}
                      </div>
                      <div className="text-[11px] text-white/45">Genres</div>
                    </div>
                    <div className="bg-[#0c0d0f] p-3 flex flex-col gap-0.5">
                      <div className="text-[24px] font-bold leading-[1.21] tracking-[-0.8px] text-white">
                        {backupStatus?.current_summary.custom_crate_count ?? 0}
                      </div>
                      <div className="text-[11px] text-white/45">Custom Crates</div>
                    </div>
                  </div>

                  {(backupStatus?.cloud_folders || []).length > 0 ? (
                    <div className="divide-y divide-white/[0.06]">
                      {backupStatus!.cloud_folders.map((cf) => (
                        <div
                          key={cf.id}
                          className="py-2.5 flex items-center justify-between gap-3"
                        >
                          <div className="min-w-0 flex-1 flex flex-col gap-[3px]">
                            <div className="text-[12px] font-medium text-white truncate">{cf.label}</div>
                            <div className="text-[10px] font-mono-tech text-white/40 truncate">
                              {cf.backup_dir}
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={() => void handleCreateBackup('cloud_folder', cf.root_path)}
                            disabled={isCreatingBackup}
                            className="shrink-0 text-[12px] font-semibold text-[#3FE0F0] hover:underline transition-colors"
                          >
                            Save Here
                          </button>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="rounded-[4px] cf-ring-faint p-3.5 text-[11px] text-white/45 space-y-1">
                      <p className="text-white/65 font-medium">No local Dropbox / Google Drive desktop folder detected</p>
                      <p>
                        Use <span className="text-white/80">Save Backup File…</span> above or connect your{' '}
                        <span className="text-white/80">Google Drive / Dropbox</span> account directly below.
                      </p>
                    </div>
                  )}
                </div>

                <div className="text-[11px] leading-[1.18] text-white/40 pt-1">
                  Audio files stay out of backups — snapshots only store labels, keys, BPMs, custom genres,
                  and crate memberships.
                </div>
              </div>
            </section>

            {/* Phase 2: Direct Google Drive & Dropbox OAuth Cloud Account Sync */}
            <section className="rounded-[4px] bg-[#0c0d0f] cf-ring-soft p-[22px] flex flex-col gap-[18px]">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div>
                  <h2 className="text-[16px] font-semibold leading-[1.19] tracking-[-0.3px] text-white">
                    Direct Cloud Account Sync (Google Drive &amp; Dropbox)
                  </h2>
                  <p className="text-[12px] text-white/50 mt-1.5">
                    Sign in via OAuth PKCE to upload <code className="font-mono-tech text-white/75">.cfbackup</code> snapshots directly to cloud storage and restore onto any Mac without desktop sync folders.
                  </p>
                </div>

                <button
                  type="button"
                  role="switch"
                  aria-checked={cloudAutoSync}
                  onClick={() => void handleToggleCloudAutoSync()}
                  className="shrink-0 flex items-center gap-2 cursor-pointer"
                >
                  <span className="text-[12px] text-white/70">Auto-Upload Saves</span>
                  <span
                    className={`relative w-9 h-5 rounded-full transition-colors ${
                      cloudAutoSync ? 'bg-[#3FE0F0]' : 'bg-white/[0.14]'
                    }`}
                  >
                    <span
                      className={`absolute top-0.5 w-4 h-4 rounded-full transition-all ${
                        cloudAutoSync ? 'left-[18px] bg-[#050506]' : 'left-0.5 bg-white/60'
                      }`}
                    />
                  </span>
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {(['google_drive', 'dropbox'] as const).map((prov) => {
                  const st = cloudAuth?.providers?.[prov];
                  const isConnected = Boolean(st?.connected);
                  const isBusy = cloudBusyProvider === prov;
                  const showSetup = Boolean(expandedCloudSetup[prov]);
                  const label = prov === 'google_drive' ? 'Google Drive' : 'Dropbox';
                  const remoteList = cloudRemoteFiles[prov] || [];

                  return (
                    <div
                      key={prov}
                      className="rounded-[4px] cf-ring-soft p-[18px] flex flex-col justify-between gap-3"
                    >
                      <div className="flex flex-col gap-3">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2.5">
                            <span className="text-[15px] font-semibold text-white">{label}</span>
                            <span
                              className={`text-[9px] font-mono-tech font-medium uppercase tracking-[1px] ${
                                isConnected
                                  ? 'text-[#3FE0F0]'
                                  : st?.has_client_id
                                  ? 'text-amber-300'
                                  : 'text-white/40'
                              }`}
                            >
                              {isConnected
                                ? 'CONNECTED'
                                : st?.has_client_id
                                ? 'READY TO SIGN IN'
                                : 'KEY NEEDED'}
                            </span>
                          </div>

                          <button
                            type="button"
                            onClick={() =>
                              setExpandedCloudSetup((prev) => ({
                                ...prev,
                                [prov]: !prev[prov],
                              }))
                            }
                            className="inline-flex items-center gap-1.5 text-[12px] font-medium text-white/80 hover:text-white shrink-0 transition-colors"
                            title="Configure OAuth Client ID / App Key"
                          >
                            <KeyRound className="w-3.5 h-3.5 text-white/50" aria-hidden="true" />
                            <span>{showSetup ? 'Hide Key' : 'App Key'}</span>
                          </button>
                        </div>

                        <div className="text-[12px] text-white/50">
                          {isConnected
                            ? `${st?.account_name || st?.account_email || 'Authenticated'} ${
                                st?.account_email && st?.account_name ? `(${st.account_email})` : ''
                              }`
                            : prov === 'google_drive'
                            ? 'Uploads into Google Drive /CrateForge Backups/'
                            : 'Uploads into Dropbox /CrateForge Backups/'}
                        </div>
                        {isConnected && st?.last_sync_at && (
                          <div className="text-[10px] font-mono-tech text-white/45">
                            Last uploaded: {new Date(st.last_sync_at).toLocaleString()} ({st.last_sync_file})
                          </div>
                        )}

                        {(showSetup || (!isConnected && !st?.has_client_id)) && (
                          <div className="flex flex-col gap-2">
                            <label className="cf-label">
                              {prov === 'google_drive'
                                ? 'GOOGLE OAUTH DESKTOP CLIENT ID'
                                : 'DROPBOX APP KEY (PKCE)'}
                            </label>
                            <input
                              type="text"
                              value={cloudClientInputs[prov].client_id}
                              onChange={(e) =>
                                setCloudClientInputs((prev) => ({
                                  ...prev,
                                  [prov]: { ...prev[prov], client_id: e.target.value },
                                }))
                              }
                              placeholder={
                                prov === 'google_drive'
                                  ? 'xxxxx.apps.googleusercontent.com'
                                  : 'Enter your Dropbox App Key'
                              }
                              className="w-full h-9 px-3 rounded-[3px] bg-[#141518] text-[12px] text-white font-mono-tech placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                            />
                            {prov === 'google_drive' && (
                              <input
                                type="password"
                                value={cloudClientInputs[prov].client_secret}
                                onChange={(e) =>
                                  setCloudClientInputs((prev) => ({
                                    ...prev,
                                    [prov]: { ...prev[prov], client_secret: e.target.value },
                                  }))
                                }
                                placeholder="Optional Google Desktop Client Secret (if configured)"
                                className="w-full h-9 px-3 rounded-[3px] bg-[#141518] text-[12px] text-white font-mono-tech placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                              />
                            )}
                            <div className="flex items-center justify-between gap-2 pt-0.5">
                              <span className="text-[10px] text-white/45">
                                Redirect: <code className="text-white/65">http://127.0.0.1/oauth/callback</code>
                              </span>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => void handleSaveCloudCredentials(prov)}
                                className="h-7 px-3 rounded-full cf-ring-strong text-white text-[11px] font-medium hover:bg-white/[0.06] disabled:opacity-50 transition-colors"
                              >
                                Save Key
                              </button>
                            </div>
                          </div>
                        )}
                      </div>

                      <div className="space-y-2.5 pt-1">
                        {isConnected ? (
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleUploadBackupToCloud(prov)}
                              className="h-8 px-3.5 rounded-full bg-white hover:bg-white/90 text-[#050506] text-[12px] font-semibold inline-flex items-center gap-1.5 disabled:opacity-50 transition-colors"
                            >
                              <UploadCloud className="w-3.5 h-3.5" aria-hidden="true" />
                              <span>{isBusy ? 'Working…' : 'Upload Snapshot'}</span>
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleListCloudBackups(prov)}
                              className="h-8 px-3 rounded-full cf-ring-strong text-[12px] text-white inline-flex items-center gap-1.5 hover:bg-white/[0.06] disabled:opacity-50 transition-colors"
                            >
                              <RefreshCw className={`w-3 h-3 ${isBusy ? 'animate-spin' : ''}`} />
                              <span>Browse Cloud</span>
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleDisconnectCloud(prov)}
                              className="ml-auto px-2.5 py-1 rounded-[4px] text-[11px] text-white/50 hover:text-red-300 hover:bg-red-500/10 transition-colors"
                            >
                              Disconnect
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleConnectCloud(prov)}
                            className="w-full h-9 px-3 rounded-full cf-ring-strong hover:bg-white/[0.06] text-[12px] font-medium text-white flex items-center justify-center gap-1.5 transition-colors disabled:opacity-50"
                          >
                            <ExternalLink className="w-3.5 h-3.5 text-white/60" aria-hidden="true" />
                            <span>{isBusy ? 'Waiting for browser sign-in…' : `Connect ${label} via Browser`}</span>
                          </button>
                        )}

                        {remoteList.length > 0 && (
                          <div className="max-h-36 overflow-y-auto divide-y divide-white/[0.06] rounded-[4px] bg-[#141518] cf-ring-faint">
                            {remoteList.map((rf) => (
                              <div
                                key={rf.id}
                                className="flex items-center justify-between gap-2 px-3 py-2 text-[11px]"
                              >
                                <div className="min-w-0">
                                  <div className="text-white/80 font-medium truncate">{rf.name}</div>
                                  <div className="text-[10px] font-mono-tech text-white/45">
                                    {rf.modified_at ? new Date(rf.modified_at).toLocaleString() : 'Cloud'} ·{' '}
                                    {Math.max(1, Math.round(rf.size_bytes / 1024))} KB
                                  </div>
                                </div>
                                <button
                                  type="button"
                                  disabled={isBusy}
                                  onClick={() => void handlePreviewCloudBackup(rf)}
                                  className="shrink-0 text-[11px] font-semibold text-[#3FE0F0] hover:underline"
                                >
                                  Preview &amp; Restore
                                </button>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>

            {/* Restore & Smart Relinking Section */}
            <section className="rounded-[4px] bg-[#0c0d0f] cf-ring-soft p-[22px] space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-[16px] font-semibold leading-[1.19] tracking-[-0.3px] text-white">
                    Restore from Backup (New Mac or Fresh Reset)
                  </h2>
                  <p className="text-[12px] text-white/50 mt-1">
                    Load any <code className="font-mono-tech text-white/75">.cfbackup</code> file. CrateForge
                    relinks local songs automatically and queues any missing tracks until you add those audio
                    files back.
                  </p>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handlePickBackupFile()}
                    className="h-9 px-4 rounded-full cf-ring-strong hover:bg-white/[0.06] text-white text-[12px] font-medium inline-flex items-center gap-2 transition-colors"
                  >
                    <UploadCloud className="w-3.5 h-3.5 text-[#3FE0F0]" />
                    <span>Choose Backup File…</span>
                  </button>
                  <label className="h-9 px-4 rounded-full cf-ring-strong hover:bg-white/[0.06] text-[12px] text-white/70 hover:text-white inline-flex items-center cursor-pointer transition-colors">
                    <span>Drop / Browse JSON</span>
                    <input
                      type="file"
                      accept=".cfbackup,.json"
                      className="hidden"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) void handleUploadBackupFileInput(f);
                        e.target.value = '';
                      }}
                    />
                  </label>
                </div>
              </div>

              {/* Restore Preview Card (shown after choosing a snapshot) */}
              {restorePreview && (
                <div className="rounded-[4px] bg-[#141518] border border-[#3FE0F0]/35 p-4 space-y-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="text-[11px] font-mono-tech text-[#3FE0F0] uppercase tracking-[1px]">
                        Ready to Restore: {restoreSourceLabel}
                      </div>
                      <div className="text-[12px] text-white/50 mt-1">
                        Created {restorePreview.created_at ? new Date(restorePreview.created_at).toLocaleString() : 'Unknown'} ·{' '}
                        {restorePreview.genre_count} genres ({restorePreview.subgenre_count} sub-genres) ·{' '}
                        {restorePreview.custom_crate_count} custom crates
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setRestorePreview(null)}
                      className="p-1 text-white/50 hover:text-white"
                      aria-label="Close restore preview"
                    >
                      <X className="w-4 h-4" />
                    </button>
                  </div>

                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-px bg-white/[0.07] text-center">
                    <div className="bg-[#0c0d0f] p-3">
                      <div className="text-sm font-bold font-mono-tech text-white">
                        {restorePreview.total_tracks}
                      </div>
                      <div className="text-[10px] text-white/45 mt-0.5">Tracks in Backup</div>
                    </div>
                    <div className="bg-[#0c0d0f] p-3">
                      <div className="text-sm font-bold font-mono-tech text-[#3FE0F0]">
                        {restorePreview.matched_local}
                      </div>
                      <div className="text-[10px] text-white/45 mt-0.5">Local Songs Matched</div>
                    </div>
                    <div className="bg-[#0c0d0f] p-3">
                      <div className="text-sm font-bold font-mono-tech text-[#3FE0F0]">
                        {restorePreview.streaming_count}
                      </div>
                      <div className="text-[10px] text-white/45 mt-0.5">Streaming Tracks</div>
                    </div>
                    <div className="bg-[#0c0d0f] p-3">
                      <div className="text-sm font-bold font-mono-tech text-amber-300">
                        {restorePreview.missing_local}
                      </div>
                      <div className="text-[10px] text-white/45 mt-0.5">Awaiting Song Files</div>
                    </div>
                  </div>

                  {/* Additional Folder Scanning + Restore Options */}
                  <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-white/[0.06] text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => void handleAddRestoreScanFolder()}
                        className="h-8 px-3 rounded-full cf-ring-strong hover:bg-white/[0.06] text-white/80 flex items-center gap-1.5 transition-colors"
                      >
                        <Folder className="w-3.5 h-3.5 text-[#3FE0F0]" />
                        <span>Add Music Folder to Scan…</span>
                      </button>
                      {restoreSearchDirs.map((dir) => (
                        <span
                          key={dir}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-[4px] bg-[#0c0d0f] cf-ring text-[11px] font-mono-tech text-white/65"
                        >
                          {dir.split('/').pop() || dir}
                          <button
                            type="button"
                            onClick={() => {
                              const next = restoreSearchDirs.filter((d) => d !== dir);
                              setRestoreSearchDirs(next);
                              if (restoreTargetPath) void handlePreviewBackupPath(restoreTargetPath, next);
                            }}
                            className="text-white/50 hover:text-white"
                          >
                            ×
                          </button>
                        </span>
                      ))}
                    </div>

                    <div className="flex flex-wrap items-center gap-3">
                      <select
                        value={restoreMergeMode}
                        onChange={(e) => setRestoreMergeMode(e.target.value as 'merge' | 'replace')}
                        className="h-8 bg-[#0c0d0f] cf-ring rounded-[4px] px-2.5 text-[11px] text-white/80 focus:outline-none"
                      >
                        <option value="merge">Merge with current library</option>
                        <option value="replace">Fresh Replace (clear current DB first)</option>
                      </select>
                      <select
                        value={restoreFileMode}
                        onChange={(e) => setRestoreFileMode(e.target.value as 'copy' | 'move')}
                        className="h-8 bg-[#0c0d0f] cf-ring rounded-[4px] px-2.5 text-[11px] text-white/80 focus:outline-none"
                      >
                        <option value="copy">Copy external songs into DJ Library</option>
                        <option value="move">Move external songs into DJ Library</option>
                      </select>
                      <label className="flex items-center gap-1.5 text-[11px] text-white/65 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={restoreSyncSerato}
                          onChange={(e) => setRestoreSyncSerato(e.target.checked)}
                          className="accent-[#3FE0F0] text-[#3FE0F0]"
                        />
                        <span>Rebuild Serato Crates</span>
                      </label>
                    </div>
                  </div>

                  {restorePreview.missing_samples.length > 0 && (
                    <div className="text-[11px] text-amber-300/90 bg-amber-500/10 border border-amber-500/20 rounded-[4px] px-3 py-2">
                      Songs not on this Mac yet will be queued automatically until you copy them back (e.g.{' '}
                      {restorePreview.missing_samples.slice(0, 3).join(', ')}).
                    </div>
                  )}

                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setRestorePreview(null)}
                      className="cf-btn-pill !h-9 !text-xs"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleConfirmRestoreBackup()}
                      disabled={isRestoringBackup}
                      className="cf-btn-primary !h-9 !text-xs disabled:opacity-50"
                    >
                      <RotateCcw className="w-3.5 h-3.5" />
                      <span>{isRestoringBackup ? 'Restoring Library…' : 'Restore Backup Now'}</span>
                    </button>
                  </div>
                </div>
              )}

              {/* Post-Restore Report Banner */}
              {lastRestoreReport && (
                <div className="rounded-[4px] bg-[#3FE0F0]/10 border border-[#3FE0F0]/30 p-3.5 text-xs text-[#BFF6FB] flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <span className="font-semibold">Restore Complete:</span> Restored{' '}
                    {lastRestoreReport.restored_local} local tracks, {lastRestoreReport.restored_streaming}{' '}
                    streaming tracks, {lastRestoreReport.genres_restored} genres, and{' '}
                    {lastRestoreReport.custom_crates_restored} custom crates.{' '}
                    {lastRestoreReport.pending_local > 0 && (
                      <span className="text-amber-300">
                        {lastRestoreReport.pending_local} local tracks queued waiting for audio files.
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => setLastRestoreReport(null)}
                    className="text-[#8CEBF5] hover:text-white"
                  >
                    Dismiss
                  </button>
                </div>
              )}

              {/* Saved Snapshots History */}
              <div className="space-y-2.5">
                <div className="cf-label">
                  Available Snapshots ({backupStatus?.backups.length ?? 0})
                </div>
                {(backupStatus?.backups || []).length === 0 ? (
                  <div className="rounded-[4px] border border-dashed border-white/[0.1] p-5 text-center text-[12px] text-white/45">
                    No backup snapshots saved yet. Click <span className="text-white/80">Save Snapshot Now</span>{' '}
                    to create your first snapshot.
                  </div>
                ) : (
                  <div className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
                    {backupStatus!.backups.map((b) => (
                      <div
                        key={b.path}
                        className="flex flex-wrap items-center justify-between gap-3 py-3 text-xs hover:bg-white/[0.03] px-2 -mx-2 rounded-[4px] transition-colors"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-2.5">
                            <span
                              className={`text-[9px] font-mono-tech uppercase tracking-[0.8px] ${
                                b.kind === 'autosave' ? 'text-[#3FE0F0]' : 'text-white/50'
                              }`}
                            >
                              {b.kind}
                            </span>
                            <span className="text-[13px] font-medium text-white truncate">{b.filename}</span>
                          </div>
                          <div className="text-[11px] font-mono-tech text-white/45 truncate mt-0.5">
                            {b.track_count} tracks · {b.genre_count} genres ·{' '}
                            {(b.size_bytes / 1024).toFixed(1)} KB ·{' '}
                            {b.modified_at ? new Date(b.modified_at).toLocaleString() : ''}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => void handlePreviewBackupPath(b.path)}
                          className="h-8 px-3.5 rounded-full cf-ring-strong hover:bg-white/[0.06] text-[12px] font-medium text-white shrink-0 transition-colors"
                        >
                          Preview &amp; Restore
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            {/* Pending Track Relinks Queue ("As long as you add your songs back") */}
            {(backupStatus?.pending_relinks || []).length > 0 && (
              <section className="rounded-[4px] bg-[#0c0d0f] border border-amber-500/35 p-[22px] space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-[15px] font-semibold text-amber-300 flex items-center gap-2">
                      <Clock className="w-4 h-4" />
                      <span>
                        Awaiting Song Files ({backupStatus!.pending_relinks.length} Pending Relinks)
                      </span>
                    </h2>
                    <p className="text-[12px] text-white/50 mt-1">
                      Copy your audio files back anywhere onto this Mac (or drop them in Ingest &amp; Route),
                      then click Relink — CrateForge will restore their genre labels and Serato crates
                      automatically.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void handleRelinkPendingTracks(false)}
                      disabled={isRelinkingPending}
                      className="h-8 px-3.5 rounded-full cf-ring-strong hover:bg-white/[0.06] text-xs text-white/80 transition-colors"
                    >
                      {isRelinkingPending ? 'Scanning…' : 'Rescan Library'}
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleRelinkPendingTracks(true)}
                      disabled={isRelinkingPending}
                      className="h-8 px-3.5 rounded-full bg-amber-500 text-black text-xs font-semibold hover:bg-amber-400 transition-colors"
                    >
                      Scan Music Folder &amp; Relink…
                    </button>
                  </div>
                </div>

                <div className="max-h-56 overflow-y-auto divide-y divide-white/[0.06] border-t border-white/[0.06]">
                  {backupStatus!.pending_relinks.map((item, idx) => (
                    <div
                      key={`${item.filename}-${idx}`}
                      className="flex items-center justify-between gap-3 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="text-white font-medium truncate">
                          {item.artist ? `${item.artist} — ` : ''}
                          {item.title || item.filename}
                        </div>
                        <div className="text-[10px] font-mono-tech text-white/45 truncate">
                          {item.filename}
                        </div>
                      </div>
                      <span className="shrink-0 text-[11px] text-white/65">
                        {item.genre || 'Queue'}
                        {item.subgenre ? ` / ${item.subgenre}` : ''}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </div>
        )}

        {activeView === 'vetter' && (
          <AudioVetterView
            libraryTracks={tracks}
            onRefreshLibrary={refreshDashboard}
            onVetterStateChange={(state) => {
              setVetterBadge({
                pending: (state.runner.pending_count || 0) + (state.runner.processing_count || 0),
                running: state.runner.status === 'running',
              });
            }}
            onToast={(msg) => triggerToast(msg)}
          />
        )}
      </main>

      {/* TAG REVIEW & SUB-GENRE OVERRIDE DRAWER */}
      {selectedTrack && isTagReviewDrawerOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby={drawerHeadingId}
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              closeTagReviewDrawer();
            }
          }}
          className="fixed inset-x-0 top-0 bottom-20 z-40 flex justify-end bg-black/75 backdrop-blur-md transition-opacity"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-[440px] h-full bg-[#0c0d0f] border-l border-white/[0.08] shadow-2xl flex flex-col justify-between p-7 overflow-y-auto"
          >
            <div className="flex flex-col gap-4">
              <div className="flex items-start justify-between gap-3 pb-4 border-b border-white/[0.07]">
                <div className="min-w-0 flex-1">
                  <span className="block text-[10px] font-semibold uppercase tracking-[1.5px] text-white/45">
                    TAG REVIEW &amp; SUB-GENRE OVERRIDE
                  </span>
                  <h2
                    id={drawerHeadingId}
                    className="text-[22px] font-bold leading-[1.23] tracking-[-0.6px] text-white mt-1.5"
                  >
                    {selectedTrack.artist} — {selectedTrack.title}
                  </h2>
                </div>
                <button
                  type="button"
                  onClick={closeTagReviewDrawer}
                  aria-label="Close tag review drawer"
                  className="w-[30px] h-[30px] rounded-full cf-ring-strong flex items-center justify-center text-white hover:bg-white/[0.06] shrink-0 transition-colors"
                >
                  <X className="w-3.5 h-3.5" aria-hidden="true" />
                </button>
              </div>

              <div className="grid grid-cols-3 gap-px bg-white/[0.07]">
                <div className="bg-[#0c0d0f] p-3 flex flex-col gap-1">
                  <div className="text-[10px] font-semibold uppercase tracking-[1.2px] text-white/40">BPM</div>
                  <div className="text-[18px] font-mono-tech font-medium text-white">
                    {overrideBpm ? `${overrideBpm}` : selectedTrack.bpm ? `${selectedTrack.bpm.toFixed(1)}` : '—'}
                  </div>
                </div>
                <div className="bg-[#0c0d0f] p-3 flex flex-col gap-1">
                  <div className="text-[10px] font-semibold uppercase tracking-[1.2px] text-white/40">KEY</div>
                  <div className="text-[18px] font-mono-tech font-medium text-white">
                    {selectedTrack.camelot_code || selectedTrack.musical_key || '—'}
                  </div>
                </div>
                <div className="bg-[#0c0d0f] p-3 flex flex-col gap-1">
                  <div className="text-[10px] font-semibold uppercase tracking-[1.2px] text-white/40">SOURCE</div>
                  <div className="text-[18px] font-mono-tech font-medium text-white capitalize">
                    {selectedTrack.source_type}
                  </div>
                </div>
              </div>

              {/* Inline Audio Preview & Scrub Player inside Override Drawer */}
              <div className="flex flex-col gap-2.5">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => togglePlayTrack(selectedTrack)}
                      className="h-9 px-4 rounded-full bg-white hover:bg-white/90 text-[#050506] text-[12px] font-semibold inline-flex items-center gap-2 transition-colors"
                    >
                      {playingTrack?.id === selectedTrack.id && isPlaying ? (
                        <>
                          <Pause className="w-3 h-3 fill-current" aria-hidden="true" />
                          <span>Pause Preview</span>
                        </>
                      ) : (
                        <>
                          <Play className="w-3 h-3 fill-current" aria-hidden="true" />
                          <span>Listen to Track</span>
                        </>
                      )}
                    </button>
                    {playingTrack?.id === selectedTrack.id && (
                      <button
                        type="button"
                        onClick={() => skipAudio(15)}
                        className="h-8 px-2.5 rounded-full cf-ring-strong hover:bg-white/[0.06] text-[11px] font-mono-tech text-white/80 transition-colors"
                      >
                        +15s
                      </button>
                    )}
                    {selectedTrack.source_type === 'local' && (
                      <button
                        type="button"
                        onClick={() => void handleRevealInFinder(selectedTrack)}
                        className="h-8 px-2.5 rounded-full cf-ring-strong hover:bg-white/[0.06] text-[11px] text-white/75 inline-flex items-center gap-1 transition-colors"
                      >
                        <Folder className="w-3 h-3" aria-hidden="true" />
                        <span>Show in Finder</span>
                      </button>
                    )}
                  </div>
                  <span className="text-[11px] text-white/40">
                    {playingTrack?.id === selectedTrack.id
                      ? `${formatTime(currentTime)} / ${formatTime(duration)}`
                      : 'Click to preview audio'}
                  </span>
                </div>

                {playingTrack?.id === selectedTrack.id && (
                  <input
                    type="range"
                    min={0}
                    max={Math.max(1, duration)}
                    step={0.5}
                    value={currentTime}
                    onChange={(e) => seekAudio(Number(e.target.value))}
                    aria-label="Scrub track preview position"
                    className="w-full accent-[#3FE0F0] cursor-pointer h-1.5"
                  />
                )}
              </div>

              <form onSubmit={handleCommitOverride} className="flex flex-col gap-4">
                {/* BPM Tempo Editor & Tap Controller */}
                <div className="py-4 border-y border-white/[0.07] flex flex-col gap-2.5">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <Activity className="w-3.5 h-3.5 text-[#3FE0F0]" aria-hidden="true" />
                      <span className="text-[14px] font-semibold text-white">BPM Tempo Editor</span>
                    </div>
                    {tapCount > 0 && (
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] font-mono-tech text-[#3FE0F0] font-medium">
                          {tapCount} {tapCount === 1 ? 'tap' : 'taps'}
                        </span>
                        <button
                          type="button"
                          onClick={handleResetTap}
                          className="text-[10px] text-white/50 hover:text-white/80 underline"
                        >
                          Reset
                        </button>
                      </div>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5">
                    {/* Numerical BPM Input */}
                    <div className="relative flex-1">
                      <input
                        ref={bpmInputRef}
                        type="text"
                        inputMode="decimal"
                        value={overrideBpm}
                        onChange={(e) => setOverrideBpm(e.target.value)}
                        placeholder="e.g. 124.0"
                        aria-label="Track BPM"
                        className="w-full h-[38px] rounded-[3px] bg-[#141518] px-3 pr-11 text-[15px] font-mono-tech font-medium text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50 transition-colors"
                      />
                      <span className="absolute right-3 top-1/2 -translate-y-1/2 text-[10px] font-semibold tracking-[1px] text-white/35 pointer-events-none">
                        BPM
                      </span>
                    </div>

                    {/* Half BPM (÷2) Button */}
                    <button
                      type="button"
                      onClick={handleHalfBpm}
                      disabled={!overrideBpm || parseFloat(overrideBpm) <= 0}
                      title="Halve BPM (÷2) — Fix doubled tempo e.g. 140 → 70 BPM"
                      className="h-[38px] px-3 rounded-[3px] cf-ring-strong text-[12px] font-medium text-white/80 hover:text-white hover:bg-white/[0.06] active:scale-95 disabled:opacity-30 disabled:pointer-events-none transition-all shrink-0"
                    >
                      ÷2 Half
                    </button>

                    {/* Double BPM (×2) Button */}
                    <button
                      type="button"
                      onClick={handleDoubleBpm}
                      disabled={!overrideBpm || parseFloat(overrideBpm) <= 0}
                      title="Double BPM (×2) — Fix halved tempo e.g. 70 → 140 BPM"
                      className="h-[38px] px-3 rounded-[3px] cf-ring-strong text-[12px] font-medium text-white/80 hover:text-white hover:bg-white/[0.06] active:scale-95 disabled:opacity-30 disabled:pointer-events-none transition-all shrink-0"
                    >
                      ×2 Double
                    </button>

                    {/* Tactile BPM Tap Button */}
                    <button
                      type="button"
                      onClick={handleTapBpm}
                      title="Tap tempo on beat to calculate BPM (resets automatically after 2.5s)"
                      className={`h-[38px] px-3.5 rounded-[3px] text-[12px] font-bold tracking-[1px] uppercase transition-all select-none shrink-0 ${
                        isTappingFeedback
                          ? 'bg-[#3FE0F0] text-[#050506] scale-95'
                          : 'bg-white hover:bg-white/90 text-[#050506] active:scale-95'
                      }`}
                    >
                      TAP
                    </button>
                  </div>

                  <div className="flex items-center justify-between text-[11px] text-white/40">
                    <span>Type exact BPM, tap beat, or use ÷2 / ×2</span>
                    {selectedTrack.bpm && overrideBpm && parseFloat(overrideBpm) !== selectedTrack.bpm && (
                      <span className="font-mono-tech text-[#3FE0F0]">
                        Orig: {selectedTrack.bpm.toFixed(1)}
                      </span>
                    )}
                  </div>
                </div>

                {/* Track-Specific Sonic Vibe & Knowledge Genre Suggestions */}
                <div className="flex flex-col gap-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Sparkles className="w-3.5 h-3.5 text-[#3FE0F0]" aria-hidden="true" />
                      <span className="text-[14px] font-semibold text-white">
                        Vibe &amp; Sound Suggestions
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={isSuggestingGenre}
                      onClick={() => selectedTrack && void fetchTrackGenreSuggestions(selectedTrack)}
                      className="inline-flex items-center gap-1.5 text-[11px] font-medium text-white/60 hover:text-white transition-colors disabled:opacity-40"
                    >
                      <RefreshCw className={`w-3 h-3 ${isSuggestingGenre ? 'animate-spin text-[#3FE0F0]' : 'text-white/40'}`} />
                      <span>{isSuggestingGenre ? 'Analyzing…' : 'Refresh'}</span>
                    </button>
                  </div>

                  {trackSuggestions?.engine && (
                    <div className="text-[9px] font-mono-tech font-medium uppercase tracking-[1px] text-white/40">
                      {trackSuggestions.engine.includes('ai_curator')
                        ? 'AI + AUDIO DSP'
                        : 'AUDIO DSP + TRACK CONTEXT'}
                    </div>
                  )}

                  {isSuggestingGenre && (
                    <div className="text-[11px] text-white/50 py-2 flex items-center gap-2 font-mono-tech">
                      <RefreshCw className="w-3.5 h-3.5 animate-spin text-[#3FE0F0]" />
                      <span>Listening to groove pulse, spectral balance &amp; track context…</span>
                    </div>
                  )}

                  {!isSuggestingGenre && trackSuggestions && (
                    <>
                      <div className="text-[12px] text-white/65 leading-[1.25]">
                        <span>{trackSuggestions.track_vibe_summary}</span>
                        {trackSuggestions.context_clues?.playlists?.length > 0 && (
                          <span>
                            {' '}· Playlists: {trackSuggestions.context_clues.playlists.slice(0, 2).join(', ')}
                          </span>
                        )}
                      </div>

                      <div className="space-y-2">
                        {trackSuggestions.suggestions.map((sug, idx) => {
                          const isSelected =
                            overrideGenre === sug.genre && overrideSubgenre === sug.subgenre;
                          return (
                            <button
                              key={`${sug.genre}-${sug.subgenre}-${idx}`}
                              type="button"
                              onClick={() =>
                                applySuggestedGenreToDrawer(sug, trackSuggestions.effective_bpm)
                              }
                              className={`w-full text-left rounded-[3px] bg-[#141518] p-3.5 flex flex-col gap-2 transition-colors cursor-pointer ${
                                isSelected
                                  ? 'ring-1 ring-[#3FE0F0]'
                                  : 'hover:bg-[#191a1e]'
                              }`}
                            >
                              <div className="flex items-center justify-between gap-2">
                                <div className="flex items-center gap-1.5 flex-wrap min-w-0">
                                  <span className="text-[14px] font-semibold text-white">
                                    {sug.genre} / {sug.subgenre}
                                  </span>
                                  {sug.is_fusion && (
                                    <span className="text-[9px] font-mono-tech uppercase px-1.5 py-0.5 rounded-[3px] bg-purple-500/20 text-purple-300">
                                      Fusion
                                    </span>
                                  )}
                                  {!sug.in_taxonomy && (
                                    <span className="text-[9px] font-mono-tech px-1.5 py-0.5 rounded-[3px] bg-[#3FE0F0]/10 text-[#3FE0F0]">
                                      + New Sub-Genre
                                    </span>
                                  )}
                                </div>
                                <div className="flex items-center gap-3 shrink-0">
                                  <span
                                    className={`text-[12px] font-mono-tech font-medium ${
                                      idx === 0 || isSelected ? 'text-[#3FE0F0]' : 'text-white/60'
                                    }`}
                                  >
                                    {Math.round(sug.confidence * 100)}%
                                  </span>
                                  <span className="text-[12px] font-semibold underline text-white">
                                    {isSelected ? 'Selected' : 'Use'}
                                  </span>
                                </div>
                              </div>
                              <div className="text-[12px] text-white/55 leading-[1.25]">
                                {sug.reason}
                              </div>
                              {sug.vibe_tags && sug.vibe_tags.length > 0 && (
                                <div className="text-[10px] font-mono-tech text-white/40 whitespace-pre truncate">
                                  {sug.vibe_tags.join('   ·   ')}
                                </div>
                              )}
                            </button>
                          );
                        })}
                      </div>
                    </>
                  )}
                </div>

                <div className="pt-2 border-t border-white/[0.07]">
                  <div className="flex items-center justify-between gap-2 flex-wrap mb-1.5">
                    <label
                      htmlFor="override-primary-genre"
                      className="cf-label shrink-0"
                    >
                      Primary Genre
                    </label>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={!overrideGenre || !genreTaxonomy[overrideGenre]}
                        onClick={() => void promptDeleteGenre(overrideGenre)}
                        title={
                          overrideGenre
                            ? `Remove "${overrideGenre}" from list`
                            : 'Select a genre first'
                        }
                        className="text-[11px] text-white/45 hover:text-red-400 flex items-center gap-1 transition-colors disabled:opacity-35 disabled:cursor-not-allowed"
                      >
                        <Trash2 className="w-3 h-3" />
                        <span>Remove Genre</span>
                      </button>
                      <span className="text-white/25">·</span>
                      <button
                        type="button"
                        onClick={() => {
                          setActiveManageGenre(
                            overrideGenre && genreTaxonomy[overrideGenre]
                              ? overrideGenre
                              : sortedGenreNames[0] || ''
                          );
                          setShowManageTaxonomyModal(true);
                        }}
                        className="text-[11px] text-white/45 hover:text-white transition-colors"
                      >
                        Manage All
                      </button>
                      <span className="text-white/25">·</span>
                      <button
                        type="button"
                        onClick={() => {
                          setTargetRowForNewGenre('override');
                          setShowAddGenreModal(true);
                        }}
                        className="text-[11px] text-[#3FE0F0] hover:underline font-medium"
                      >
                        + Add New Genre
                      </button>
                    </div>
                  </div>
                  <select
                    id="override-primary-genre"
                    autoFocus
                    value={overrideGenre}
                    onChange={(e) => {
                      const g = e.target.value;
                      setOverrideGenre(g);
                      setSelectedParentGenreForSub(g);
                      const defaultSubs = sortSubs(
                        genreTaxonomy[g] || REFERENCE_GENRE_TAXONOMY[g] || []
                      );
                      setOverrideSubgenre(defaultSubs[0] || '');
                    }}
                    className="w-full h-9 rounded-[3px] bg-[#141518] px-3 text-[12px] text-white focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50"
                  >
                    {sortedGenreNames.length === 0 && !overrideGenre && (
                      <option value="" className="bg-[#0c0d0f] text-white/50">
                        No primary genres yet — click &quot;+ Add New Genre&quot;
                      </option>
                    )}
                    {overrideGenre && !sortedGenreNames.includes(overrideGenre) && (
                      <option value={overrideGenre} className="bg-[#0c0d0f] text-white">
                        {overrideGenre}
                      </option>
                    )}
                    {sortedGenreNames.map((g) => (
                      <option key={g} value={g} className="bg-[#0c0d0f] text-white">
                        {g}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <label
                      htmlFor="override-subgenre"
                      className="cf-label"
                    >
                      Sub-Genre ({overrideGenre ? `${overrideGenre} - ${overrideSubgenre || 'None'}` : 'None'})
                    </label>
                    <button
                      type="button"
                      onClick={() => {
                        setActiveManageGenre(
                          overrideGenre && genreTaxonomy[overrideGenre]
                            ? overrideGenre
                            : sortedGenreNames[0] || ''
                        );
                        setShowManageTaxonomyModal(true);
                      }}
                      className="text-[11px] text-white/45 hover:text-white transition-colors"
                    >
                      Manage Taxonomy
                    </button>
                  </div>
                  {(() => {
                    const baseOverrideSubs =
                      genreTaxonomy[overrideGenre] ||
                      (overrideGenre ? REFERENCE_GENRE_TAXONOMY[overrideGenre] || [] : []);
                    const overrideSubOptions = sortSubs(
                      overrideSubgenre && !baseOverrideSubs.includes(overrideSubgenre)
                        ? [...baseOverrideSubs, overrideSubgenre]
                        : baseOverrideSubs
                    );
                    return (
                      <>
                        <select
                          id="override-subgenre"
                          value={overrideSubgenre}
                          onChange={(e) => setOverrideSubgenre(e.target.value)}
                          className="w-full h-9 rounded-[3px] bg-[#141518] px-3 text-[12px] text-white focus:outline-none focus:ring-1 focus:ring-[#3FE0F0]/50 mb-2"
                        >
                          {overrideSubOptions.length === 0 && (
                            <option value="" className="bg-[#0c0d0f] text-white/50">
                              {overrideGenre ? 'No sub-genres defined' : 'Select or create a primary genre first'}
                            </option>
                          )}
                          {overrideSubOptions.map((sg) => (
                            <option key={sg} value={sg} className="bg-[#0c0d0f] text-white">
                              {sg}
                            </option>
                          ))}
                        </select>
                        <div className="grid grid-cols-2 gap-1.5 max-h-40 overflow-y-auto pr-1">
                          {overrideSubOptions.map((sg) => (
                            <div
                              key={sg}
                              onClick={() => setOverrideSubgenre(sg)}
                              className={`group relative py-2 pl-3 pr-2 rounded-[3px] text-[12px] text-left transition-colors flex items-center justify-between gap-1 cursor-pointer ${
                                overrideSubgenre === sg
                                  ? 'bg-white text-[#050506] font-semibold'
                                  : 'bg-[#141518] text-white/65 hover:text-white hover:bg-[#191a1e]'
                              }`}
                            >
                              <span className="truncate">{sg}</span>
                              <div className="flex items-center gap-0.5 shrink-0">
                                <button
                                  type="button"
                                  title={`Rename "${sg}" across all tracks & crates`}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setEditingTaxonomyItem({
                                      type: 'subgenre',
                                      oldName: sg,
                                      parentGenre: overrideGenre,
                                    });
                                    setEditTaxonomyInput(sg);
                                  }}
                                  className={`p-1 rounded-[3px] transition-colors opacity-60 group-hover:opacity-100 ${
                                    overrideSubgenre === sg
                                      ? 'text-black/70 hover:text-black hover:bg-black/10'
                                      : 'text-white/45 hover:text-white hover:bg-white/[0.08]'
                                  }`}
                                >
                                  <Pencil className="w-3 h-3" />
                                </button>
                                <button
                                  type="button"
                                  title={`Remove "${sg}" from sub-genre list`}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    void promptDeleteSubgenre(overrideGenre, sg);
                                  }}
                                  className={`p-1 rounded-[3px] transition-colors ${
                                    overrideSubgenre === sg
                                      ? 'text-black/50 hover:text-red-600 hover:bg-black/10'
                                      : 'text-white/45 hover:text-red-400 hover:bg-white/[0.08]'
                                  }`}
                                >
                                  <X className="w-3.5 h-3.5" />
                                </button>
                              </div>
                            </div>
                          ))}
                        </div>
                      </>
                    );
                  })()}
                </div>

                <div className="flex items-center justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={closeTagReviewDrawer}
                    className="cf-btn-pill !h-9 !text-xs"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={isSavingOverride || !overrideGenre}
                    className="cf-btn-primary !h-9 !text-xs"
                  >
                    {isSavingOverride ? 'Updating…' : 'Save & Re-Route'}
                  </button>
                </div>
              </form>
            </div>

            <div className="pt-4 mt-4 border-t border-white/[0.07] text-[10px] font-mono-tech text-white/40 flex items-center justify-between">
              <span>ESC to close</span>
              <span>ID3v2 / Serato GEOB &amp; Streaming XML Safe</span>
            </div>
          </div>
        </div>
      )}

      {/* Right-Click Context Menu on Created Crates (Serato Hierarchy) */}
      {crateContextMenu && (
        <div
          data-context-menu="true"
          data-crate-context="true"
          style={{
            position: 'fixed',
            left: `${Math.min(window.innerWidth - 220, Math.max(10, crateContextMenu.x))}px`,
            top: `${Math.min(window.innerHeight - 200, Math.max(10, crateContextMenu.y))}px`,
          }}
          className="z-[90] min-w-[210px] rounded-[4px] bg-[#0c0d0f] border border-white/[0.12] p-1.5 text-xs text-white shadow-2xl space-y-1"
          onClick={(e) => e.stopPropagation()}
        >
          <div className="px-2.5 py-1.5 border-b border-white/[0.1] text-[11px] font-mono-tech text-white/50 truncate">
            {crateContextMenu.itemType === 'genre' ? 'Genre Crate' : 'Sub-Genre Crate'}: <span className="text-white font-semibold">{crateContextMenu.name}</span>
          </div>

          <button
            type="button"
            onClick={() => {
              const { itemType, name, parentGenre } = crateContextMenu;
              setCrateContextMenu(null);
              setEditingTaxonomyItem({
                type: itemType,
                oldName: name,
                parentGenre,
              });
              setEditTaxonomyInput(name);
            }}
            className="w-full px-2.5 py-1.5 rounded-[4px] hover:bg-white/[0.08] text-left flex items-center gap-2 text-white/80 hover:text-white transition-colors"
          >
            <Pencil className="w-3.5 h-3.5 text-[#3FE0F0]" />
            <span>Rename {crateContextMenu.itemType === 'genre' ? 'Genre' : 'Sub-Genre'}…</span>
          </button>

          {crateContextMenu.itemType === 'genre' && (
            <button
              type="button"
              onClick={() => {
                const gName = crateContextMenu.name;
                setCrateContextMenu(null);
                setSelectedParentGenreForSub(gName);
                setShowAddSubgenreModal(true);
              }}
              className="w-full px-2.5 py-1.5 rounded-[4px] hover:bg-white/[0.08] text-left flex items-center gap-2 text-white/80 hover:text-white transition-colors"
            >
              <Plus className="w-3.5 h-3.5 text-[#3FE0F0]" />
              <span>Add Sub-Genre to {crateContextMenu.name}…</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              if (crateContextMenu.cratePath) {
                navigateTo('crate_detail', crateContextMenu.cratePath);
              }
              setCrateContextMenu(null);
            }}
            className="w-full px-2.5 py-1.5 rounded-[4px] hover:bg-white/[0.08] text-left flex items-center gap-2 text-white/80 hover:text-white transition-colors"
          >
            <FolderOpen className="w-3.5 h-3.5 text-white/50" />
            <span>Inspect Tracks in Crate</span>
          </button>

          <button
            type="button"
            onClick={() => {
              const { itemType, name, parentGenre } = crateContextMenu;
              setCrateContextMenu(null);
              if (itemType === 'genre') {
                void promptDeleteGenre(name);
              } else if (parentGenre) {
                void promptDeleteSubgenre(parentGenre, name);
              }
            }}
            className="w-full px-2.5 py-1.5 rounded-[4px] hover:bg-red-500/10 text-left flex items-center gap-2 text-red-400 transition-colors border-t border-white/[0.08] pt-1.5"
          >
            <Trash2 className="w-3.5 h-3.5 text-red-400" />
            <span>Delete / Remove Crate…</span>
          </button>
        </div>
      )}

      {/* Right-Click Track Context Menu (Persistent on Single Right-Click until Decision) */}
      {contextMenuTrack && (
        <div
          id="track-context-menu"
          ref={contextMenuRef}
          style={{
            position: 'fixed',
            left: `${contextMenuPos.x}px`,
            top: `${contextMenuPos.y}px`,
          }}
          className="z-50 min-w-[220px] rounded-[4px] bg-[#0c0d0f] border border-white/[0.12] p-1.5 text-xs text-white shadow-2xl"
        >
          <div
            {...({ focusgroup: 'menu nomemory' } as React.HTMLAttributes<HTMLDivElement>)}
            aria-label={`Actions for ${contextMenuTrack.title}`}
            className="flex flex-col gap-0.5"
          >
            <div className="px-2.5 py-1.5 text-[11px] font-medium text-white/50 truncate border-b border-white/[0.1] mb-0.5">
              {contextMenuTrack.title}
            </div>
            {contextMenuTrack.source_type === 'local' && (
              <button
                type="button"
                onClick={() => {
                  const tr = contextMenuTrack;
                  closeTrackContextMenu();
                  void handleRevealInFinder(tr);
                }}
                className="w-full px-2.5 py-2 rounded-[4px] text-left hover:bg-white/[0.08] flex items-center gap-2.5 transition-colors"
              >
                <Folder className="w-3.5 h-3.5 text-[#3FE0F0] shrink-0" aria-hidden="true" />
                <span>Show in Finder</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                const tr = contextMenuTrack;
                closeTrackContextMenu();
                togglePlayTrack(tr);
              }}
              className="w-full px-2.5 py-2 rounded-[4px] text-left hover:bg-white/[0.08] flex items-center gap-2.5 transition-colors"
            >
              {playingTrack?.id === contextMenuTrack.id && isPlaying ? (
                <>
                  <Pause className="w-3.5 h-3.5 text-white/65 shrink-0" aria-hidden="true" />
                  <span>Pause Preview</span>
                </>
              ) : (
                <>
                  <Play className="w-3.5 h-3.5 text-white/65 shrink-0" aria-hidden="true" />
                  <span>Play Preview</span>
                </>
              )}
            </button>
            {selectedLibraryCount > 1 && selectedLibraryIds[contextMenuTrack.id] && (
              <button
                type="button"
                onClick={() => {
                  closeTrackContextMenu();
                  openBatchLabelModal();
                }}
                className="w-full px-2.5 py-2 rounded-[4px] text-left bg-white/[0.06] hover:bg-white hover:text-black border border-white/[0.1] text-white flex items-center gap-2.5 transition-colors font-semibold"
              >
                <SlidersHorizontal className="w-3.5 h-3.5 text-[#3FE0F0] shrink-0" aria-hidden="true" />
                <span>Batch Label Selected ({selectedLibraryCount})…</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                const tr = contextMenuTrack;
                closeTrackContextMenu();
                openTagReviewDrawer(tr);
              }}
              className="w-full px-2.5 py-2 rounded-[4px] text-left hover:bg-white/[0.08] flex items-center gap-2.5 transition-colors"
            >
              <SlidersHorizontal className="w-3.5 h-3.5 text-white/65 shrink-0" aria-hidden="true" />
              <span>Override Genre / Sub-Genre</span>
            </button>
            {Boolean(contextMenuTrack.genre && contextMenuTrack.genre.trim()) && (
              <button
                type="button"
                onClick={() => {
                  const tr = contextMenuTrack;
                  closeTrackContextMenu();
                  void handleResetTrackToQueue(tr);
                }}
                className="w-full px-2.5 py-2 rounded-[4px] text-left hover:bg-white/[0.08] flex items-center gap-2.5 transition-colors text-[#3FE0F0]"
              >
                <RotateCcw className="w-3.5 h-3.5 text-[#3FE0F0] shrink-0" aria-hidden="true" />
                <span>Send Back to Queue</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                const tr = contextMenuTrack;
                closeTrackContextMenu();
                setDeleteTrackModal({ type: 'single', track: tr });
              }}
              className="w-full px-2.5 py-2 rounded-[4px] text-left text-red-400 hover:bg-red-500/15 flex items-center gap-2.5 transition-colors"
            >
              <Trash2 className="w-3.5 h-3.5 text-red-400 shrink-0" aria-hidden="true" />
              <span>Remove from Library…</span>
            </button>
          </div>
        </div>
      )}

      {/* Floating Multi-Track Selection Bar (appears once > 1 track is selected in Library or Streaming Sync) */}
      {((activeView === 'library' && selectedLibraryCount > 1) ||
        (activeView === 'streaming' && streamSelectedCount > 1)) && (
        <div
          className="fixed bottom-24 left-1/2 -translate-x-1/2 z-40 flex items-center gap-3 px-4 py-2.5 rounded-[4px] bg-[#16171b]/95 backdrop-blur-md border border-white/[0.12] shadow-2xl"
        >
          <span className="text-xs font-mono-tech font-bold text-white pl-1">
            {activeView === 'streaming' ? streamSelectedCount : selectedLibraryCount} selected
          </span>
          <button
            type="button"
            onClick={() =>
              void handleOpenBatchSmartSuggest(activeView === 'streaming' ? 'streaming' : 'library')
            }
            className="group/sug px-3 py-1.5 rounded-[4px] bg-[#111214] hover:bg-white hover:text-black text-white border border-white/[0.12] text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5 text-[#3FE0F0] group-hover/sug:text-black" aria-hidden="true" />
            <span>Suggest Each</span>
          </button>
          <button
            type="button"
            onClick={() => openBatchLabelModal(activeView === 'streaming' ? 'streaming' : 'library')}
            className="hw-btn px-4 py-1.5 rounded-[4px] bg-white hover:bg-zinc-200 text-black text-xs font-semibold flex items-center gap-1.5 shadow-md active:scale-95 transition-all cursor-pointer"
          >
            <SlidersHorizontal className="w-3.5 h-3.5" aria-hidden="true" />
            <span>
              Label Selected ({activeView === 'streaming' ? streamSelectedCount : selectedLibraryCount})
            </span>
          </button>
          <button
            type="button"
            onClick={() =>
              activeView === 'streaming' ? setSelectedStreamKeys({}) : setSelectedLibraryIds({})
            }
            aria-label="Clear selection"
            className="p-1 rounded-full text-white/65 hover:text-white hover:bg-white/10 transition-colors"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Hidden HTML5 Audio Engine + Always-Docked 3-Column Bottom TIDAL Transport Bar */}
      <audio
        ref={audioRef}
        loop={repeatMode}
        onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
        onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || 0)}
        onEnded={() => {
          if (!repeatMode) {
            if (autoAdvance) {
              handlePlayNext(true);
            } else {
              setIsPlaying(false);
            }
          }
        }}
        onPause={() => setIsPlaying(false)}
        onPlay={() => setIsPlaying(true)}
      />

      <footer
        aria-label="Audio transport bar"
        className="fixed bottom-0 left-0 right-0 z-40 h-20 bg-[#0a0a0c] border-t border-white/[0.08] px-5 flex items-center justify-between gap-4"
      >
        {/* Left Column: 52x52 Cover Tile + Title + Artist + Playing From */}
        <div className="w-[320px] min-w-0 flex items-center gap-3">
          <div
            className={`w-[52px] h-[52px] shrink-0 ${
              dockTrack
                ? `bg-gradient-to-br ${getCoverGradient(`${dockTrack.genre}-${dockTrack.artist}-${dockTrack.title}`)}`
                : 'bg-[#0b1111] border border-white/[0.08]'
            } flex items-center justify-center select-none`}
          >
            {dockTrack ? (
              <span className="text-[13px] font-bold text-white/75 select-none">
                {getCoverMonogram(dockTrack.title, dockTrack.artist)}
              </span>
            ) : (
              <img
                src={crateforgeMark}
                alt=""
                aria-hidden="true"
                width={256}
                height={256}
                draggable={false}
                className="w-6 h-6 object-contain opacity-75 select-none pointer-events-none"
              />
            )}
          </div>
          <div className="min-w-0 flex-1 flex flex-col gap-[3px]">
            <div className="text-[13px] leading-[1.23] font-semibold text-white truncate">
              {dockTrack ? dockTrack.title : 'CrateForge Ready'}
            </div>
            <div className="text-[12px] leading-[1.25] text-white/55 truncate">
              {dockTrack
                ? `${dockTrack.artist}${dockTrack.genre ? ` · ${dockTrack.genre}` : ''}${
                    dockTrack.subgenre ? ` / ${dockTrack.subgenre}` : ''
                  }`
                : 'Select or ingest a track to preview'}
            </div>
            <div className="text-[9px] leading-[1.22] font-semibold tracking-[1.2px] uppercase text-white/40 truncate whitespace-pre">
              {`Playing from  ${activeSourceLabel}`}
            </div>
          </div>
        </div>

        {/* Center Column: Shuffle / Prev / Play-Pause / Next / Repeat + Scrub Progress Bar */}
        <div className="w-[460px] min-w-0 flex flex-col items-center justify-center gap-2">
          <div className="flex items-center gap-[22px]">
            <button
              type="button"
              onClick={() => setShuffleMode((s) => !s)}
              aria-pressed={shuffleMode}
              aria-label="Toggle shuffle"
              title={shuffleMode ? 'Shuffle ON' : 'Shuffle OFF'}
              className={`transition-colors ${
                shuffleMode ? 'text-[#3FE0F0]' : 'text-white/25 hover:text-white'
              }`}
            >
              <Shuffle className="w-4 h-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              disabled={activeQueueForTransport.length === 0 && !playingTrack}
              onClick={handlePlayPrevious}
              aria-label="Previous track"
              title="Previous track"
              className="text-white hover:text-white/80 transition-colors disabled:opacity-35 disabled:cursor-not-allowed"
            >
              <SkipBack className="w-[18px] h-[18px] fill-current" aria-hidden="true" />
            </button>
            <button
              type="button"
              disabled={!dockTrack}
              onClick={() => {
                if (playingTrack) {
                  togglePlayTrack(playingTrack);
                } else if (dockTrack) {
                  togglePlayTrack(dockTrack);
                }
              }}
              aria-label={isPlaying ? 'Pause track' : 'Play track'}
              className="w-9 h-9 rounded-full bg-white hover:bg-white/85 text-[#050506] flex items-center justify-center shrink-0 transition-transform active:scale-95 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {isPlaying ? (
                <Pause className="w-4 h-4 fill-current" aria-hidden="true" />
              ) : (
                <Play className="w-4 h-4 fill-current ml-0.5" aria-hidden="true" />
              )}
            </button>
            <button
              type="button"
              disabled={activeQueueForTransport.length === 0 && !playingTrack}
              onClick={() => handlePlayNext(false)}
              aria-label="Next track"
              title="Next track"
              className="text-white hover:text-white/80 transition-colors disabled:opacity-35 disabled:cursor-not-allowed"
            >
              <SkipForward className="w-[18px] h-[18px] fill-current" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => setRepeatMode((r) => !r)}
              aria-pressed={repeatMode}
              aria-label="Toggle repeat"
              title={repeatMode ? 'Repeat Track ON' : 'Repeat Track OFF'}
              className={`transition-colors ${
                repeatMode ? 'text-[#3FE0F0]' : 'text-white/25 hover:text-white'
              }`}
            >
              <Repeat className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>

          <div className="w-full flex items-center gap-2.5">
            <span className="font-mono-tech text-[10px] leading-[1.3] text-white/45 w-7 text-right shrink-0">
              {formatTime(currentTime)}
            </span>
            <div className="relative flex-1 h-3 flex items-center group">
              <div className="absolute inset-x-0 h-[3px] rounded-[2px] bg-white/[0.14]" />
              <div
                className="absolute left-0 h-[3px] rounded-[2px] bg-white group-hover:bg-[#3FE0F0] transition-colors"
                style={{ width: `${duration > 0 ? Math.min(100, (currentTime / duration) * 100) : 0}%` }}
              />
              <input
                type="range"
                min={0}
                max={Math.max(1, duration)}
                step={0.5}
                value={currentTime}
                disabled={!playingTrack}
                onChange={(e) => seekAudio(Number(e.target.value))}
                aria-label="Track playback position"
                className="absolute inset-0 w-full h-full opacity-0 cursor-pointer disabled:cursor-not-allowed"
              />
            </div>
            <span className="font-mono-tech text-[10px] leading-[1.3] text-white/45 w-7 shrink-0">
              {formatTime(duration)}
            </span>
          </div>
        </div>

        {/* Right Column: Auto-Next Toggle, Tag Review Drawer, Reveal in Finder & Serato GEOB Safe Badge */}
        <div className="w-[320px] min-w-0 flex items-center justify-end gap-2">
          {renderAutoAdvanceToggle('dock')}
          {dockTrack?.source_type === 'local' && (
            <button
              type="button"
              onClick={() => void handleRevealInFinder(dockTrack)}
              title="Show track in Finder"
              aria-label="Show track in Finder"
              className="h-[30px] px-2.5 rounded-[4px] cf-ring text-[11px] font-medium text-white inline-flex items-center gap-1.5 hover:bg-white/[0.06] transition-colors shrink-0"
            >
              <Folder className="w-[13px] h-[13px] text-white/50" aria-hidden="true" />
              <span className="hidden 2xl:inline">Finder</span>
            </button>
          )}
          <button
            type="button"
            disabled={!dockTrack}
            onClick={() => dockTrack && openTagReviewDrawer(dockTrack)}
            title="Open Tag Review Drawer"
            aria-label="Open Tag Review Drawer"
            className="h-[30px] px-2.5 rounded-[4px] cf-ring text-[11px] font-medium text-white inline-flex items-center gap-1.5 hover:bg-white/[0.06] transition-colors disabled:opacity-40 disabled:cursor-not-allowed shrink-0"
          >
            <SlidersHorizontal className="w-[13px] h-[13px] text-white/50" aria-hidden="true" />
            <span>Tag Review</span>
          </button>
          <span className="hidden xl:inline text-[9px] leading-[1.33] font-mono-tech font-medium tracking-[1px] text-[#3FE0F0] whitespace-nowrap shrink-0 select-none">
            MAX · GEOB SAFE
          </span>
        </div>
      </footer>

      {/* Dynamic Add New Primary Genre Dialog Modal */}
      {showAddGenreModal && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setShowAddGenreModal(false);
              setNewGenreInput('');
            }
          }}
          className="fixed inset-0 z-[70] flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm cursor-pointer"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="add-genre-title"
            onClick={(e) => e.stopPropagation()}
            className="bg-[#0c0d0f] border border-white/[0.1] rounded-[4px] p-6 max-w-md w-full shadow-2xl space-y-4 cursor-default"
          >
            <div>
              <h3 id="add-genre-title" className="text-base font-semibold text-white">
                Add New Primary Genre
              </h3>
              <p className="text-xs text-white/50 mt-1">
                Create a new main genre tag. This will be added to your taxonomy and Serato crate hierarchy.
              </p>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleAddNewGenre(newGenreInput, targetRowForNewGenre);
              }}
              className="space-y-4"
            >
              <div>
                <label htmlFor="new-genre-input" className="block text-xs text-white/65 mb-1.5 font-medium">
                  Genre Name
                </label>
                <input
                  id="new-genre-input"
                  type="text"
                  autoFocus
                  required
                  value={newGenreInput}
                  onChange={(e) => setNewGenreInput(e.target.value)}
                  placeholder="e.g. Afrobeats, Amapiano, Tech House…"
                  className="w-full h-10 rounded-[4px] bg-black border border-white/[0.12] px-3 text-sm text-white placeholder:text-white/40 focus:outline-none focus:border-[#3FE0F0]"
                />
              </div>

              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => {
                    setShowAddGenreModal(false);
                    setNewGenreInput('');
                  }}
                  className="px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.12] text-white/65 hover:text-white text-xs font-medium transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!newGenreInput.trim()}
                  className="hw-btn px-4 py-2 rounded-[4px] bg-white hover:bg-zinc-200 text-black text-xs font-semibold disabled:opacity-50 transition-colors shadow-sm"
                >
                  Add &amp; Select Genre
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Dynamic Add New Sub-Genre Dialog Modal */}
      {showAddSubgenreModal && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setShowAddSubgenreModal(false);
              setNewSubgenreInput('');
            }
          }}
          className="fixed inset-0 z-[70] flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm cursor-pointer"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="add-subgenre-title"
            onClick={(e) => e.stopPropagation()}
            className="bg-[#0c0d0f] border border-white/[0.1] rounded-[4px] p-6 max-w-md w-full shadow-2xl space-y-4 cursor-default"
          >
            <div>
              <h3 id="add-subgenre-title" className="text-base font-semibold text-white">
                Add New Sub-Genre
              </h3>
              <p className="text-xs text-white/50 mt-1">
                Add a custom sub-genre under <span className="text-[#3FE0F0] font-semibold">{selectedParentGenreForSub}</span>. Writes <span className="font-mono text-white/80">"{selectedParentGenreForSub} / [New Sub-Genre]"</span> to Serato.
              </p>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleAddNewSubgenre(selectedParentGenreForSub, newSubgenreInput, targetRowForNewSub);
              }}
              className="space-y-4"
            >
              <div>
                <label htmlFor="target-parent-genre" className="block text-xs text-white/65 mb-1.5 font-medium">
                  Primary Genre
                </label>
                <select
                  id="target-parent-genre"
                  value={selectedParentGenreForSub}
                  onChange={(e) => setSelectedParentGenreForSub(e.target.value)}
                  className="w-full h-10 rounded-[4px] bg-black border border-white/[0.12] px-3 text-xs text-white focus:outline-none focus:border-[#3FE0F0]"
                >
                  {sortedGenreNames.length === 0 && (
                    <option value="">Create a primary genre first</option>
                  )}
                  {sortedGenreNames.map((g) => (
                    <option key={g} value={g}>
                      {g}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor="new-subgenre-input" className="block text-xs text-white/65 mb-1.5 font-medium">
                  New Sub-Genre Name
                </label>
                <input
                  id="new-subgenre-input"
                  type="text"
                  autoFocus
                  required
                  value={newSubgenreInput}
                  onChange={(e) => setNewSubgenreInput(e.target.value)}
                  placeholder="e.g. Melodic Deep House, Chicago Classics, 90s Club…"
                  className="w-full h-10 rounded-[4px] bg-black border border-white/[0.12] px-3 text-sm text-white placeholder:text-white/40 focus:outline-none focus:border-[#3FE0F0]"
                />
              </div>

              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => {
                    setShowAddSubgenreModal(false);
                    setNewSubgenreInput('');
                  }}
                  className="px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.12] text-white/65 hover:text-white text-xs font-medium transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={
                    !newSubgenreInput.trim() ||
                    !selectedParentGenreForSub ||
                    !genreTaxonomy[selectedParentGenreForSub]
                  }
                  className="hw-btn px-4 py-2 rounded-[4px] bg-white hover:bg-zinc-200 text-black text-xs font-semibold disabled:opacity-50 transition-colors shadow-sm"
                >
                  Add &amp; Select Sub-Genre
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
      {/* Manage Taxonomy Modal */}
      {showManageTaxonomyModal && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              closeManageTaxonomyModal();
            }
          }}
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/85 backdrop-blur-md cursor-pointer"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="manage-taxonomy-title"
            onClick={(e) => e.stopPropagation()}
            className="bg-[#0c0d0f] border border-white/[0.1] rounded-[4px] p-6 max-w-3xl w-full shadow-2xl flex flex-col max-h-[85vh] cursor-default"
          >
            <div className="flex items-center justify-between pb-4 border-b border-white/[0.1] gap-3">
              <div>
                <h3 id="manage-taxonomy-title" className="text-base font-semibold text-white flex items-center gap-2 flex-wrap">
                  <Settings2 className="w-4 h-4 text-[#3FE0F0]" />
                  <span>Manage Genre &amp; Sub-Genre Taxonomy</span>
                  {genreAliases.length > 0 && (
                    <span className="text-[10px] font-mono-tech px-2 py-0.5 rounded-[3px] bg-[#3FE0F0]/10 border border-[#3FE0F0]/30 text-[#3FE0F0]">
                      {genreAliases.length} active alias{genreAliases.length === 1 ? '' : 'es'}
                    </span>
                  )}
                </h3>
                <p className="text-xs text-white/50 mt-0.5">
                  Add, rename, remove, or check tags to bulk-merge overlapping genres/sub-genres into a single survivor with persistent alias mapping.
                </p>
              </div>
              <button
                type="button"
                aria-label="Close taxonomy manager"
                onClick={closeManageTaxonomyModal}
                className="p-1 rounded-[4px] text-white/50 hover:text-white hover:bg-white/[0.08]"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {lastMergeUndo && (
              <div
                role="status"
                aria-live="polite"
                className="mt-3 px-3.5 py-2.5 rounded-[4px] bg-[#3FE0F0]/10 border border-[#3FE0F0]/30 flex items-center justify-between gap-3 text-xs"
              >
                <div className="flex items-center gap-2 text-white/90 min-w-0">
                  <CheckCircle2 className="w-4 h-4 text-[#3FE0F0] shrink-0" aria-hidden="true" />
                  <span className="truncate">{lastMergeUndo.summary}</span>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    disabled={isUndoingMerge}
                    onClick={() => void handleUndoTaxonomyMerge(lastMergeUndo.mergeId)}
                    className="px-2.5 py-1 rounded-[3px] bg-[#111214] hover:bg-white/[0.1] border border-[#3FE0F0]/40 text-[#3FE0F0] font-semibold text-[11px] flex items-center gap-1 transition-colors cursor-pointer disabled:opacity-50"
                  >
                    <Undo2 className="w-3 h-3" aria-hidden="true" />
                    <span>{isUndoingMerge ? 'Undoing…' : 'Undo Merge'}</span>
                  </button>
                  <button
                    type="button"
                    aria-label="Dismiss merge summary"
                    onClick={() => setLastMergeUndo(null)}
                    className="p-1 rounded-[3px] text-white/50 hover:text-white hover:bg-white/[0.08] cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" aria-hidden="true" />
                  </button>
                </div>
              </div>
            )}

            <div className="grid grid-cols-2 gap-4 py-4 overflow-y-auto flex-1 min-h-[300px]">
              {/* Primary Genres List */}
              <div className="bg-black border border-white/[0.1] rounded-[4px] p-3 flex flex-col">
                <div className="flex items-center justify-between pb-2 mb-2 border-b border-white/[0.1] gap-2">
                  <span className="text-xs font-semibold text-white/65 uppercase tracking-wider">
                    Primary Genres ({Object.keys(genreTaxonomy).length})
                  </span>
                  {selectedMergeGenres.length > 0 && (
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="text-[10px] font-mono-tech px-1.5 py-0.5 rounded-[3px] bg-[#3FE0F0]/15 text-[#3FE0F0] border border-[#3FE0F0]/30">
                        {selectedMergeGenres.length} selected
                      </span>
                      <button
                        type="button"
                        onClick={clearMergeSelection}
                        className="text-[10px] text-white/55 hover:text-white underline cursor-pointer"
                      >
                        Clear
                      </button>
                    </div>
                  )}
                </div>
                <div className="space-y-1 overflow-y-auto flex-1 pr-1 max-h-[280px]">
                  {sortedGenreNames.length === 0 ? (
                    <div className="py-10 px-3 text-center text-xs text-white/50 leading-relaxed">
                      No primary genres defined yet. Click 'Add New Primary Genre' below to create your first genre.
                    </div>
                  ) : (
                    sortedGenreNames.map((g) => {
                      const gCount = primaryGenreCounts.get(g.toLowerCase()) || 0;
                      const isChecked = selectedMergeGenres.includes(g);
                      return (
                        <div
                          key={g}
                          onClick={() => {
                            setActiveManageGenre(g);
                            if (mergeSelectionTier === 'subgenre') {
                              setSelectedMergeSubgenres([]);
                              setMergeSelectionTier(null);
                            }
                          }}
                          className={`group px-2.5 py-1.5 rounded-[4px] text-xs flex items-center justify-between gap-2 cursor-pointer transition-colors ${
                            activeManageGenre === g
                              ? 'bg-white/[0.06] text-white font-semibold border border-[#3FE0F0]/40'
                              : isChecked
                              ? 'bg-[#3FE0F0]/[0.06] text-white border border-[#3FE0F0]/25'
                              : 'text-white/65 hover:bg-white/[0.04] border border-transparent'
                          }`}
                        >
                          <div className="flex items-center gap-2 min-w-0 flex-1">
                            <input
                              type="checkbox"
                              className="cf-checkbox"
                              checked={isChecked}
                              aria-label={`Select primary genre ${g} for merge`}
                              onClick={(e) => e.stopPropagation()}
                              onChange={() => toggleMergeGenreSelection(g)}
                            />
                            <span className="truncate">{g}</span>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            <span
                              title={`${gCount} track${gCount === 1 ? '' : 's'} tagged ${g}`}
                              className={`text-[10px] font-mono-tech px-1.5 py-0.5 rounded-[3px] ${
                                gCount === 0
                                  ? 'text-white/35 bg-white/[0.03]'
                                  : 'text-white/70 bg-white/[0.06]'
                              }`}
                            >
                              {gCount}
                            </span>
                            <button
                              type="button"
                              title={`Edit "${g}" genre name`}
                              onClick={(e) => {
                                e.stopPropagation();
                                setEditingTaxonomyItem({ type: 'genre', oldName: g });
                                setEditTaxonomyInput(g);
                              }}
                              className="opacity-60 group-hover:opacity-100 p-1 hover:text-white hover:bg-white/[0.08] rounded-[3px] transition-all cursor-pointer"
                            >
                              <Pencil className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              title={`Remove "${g}" genre`}
                              onClick={(e) => {
                                e.stopPropagation();
                                void promptDeleteGenre(g);
                              }}
                              className="opacity-60 group-hover:opacity-100 p-1 hover:text-red-400 hover:bg-red-500/20 rounded-[3px] transition-all cursor-pointer"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
                <div className="pt-3 mt-2 border-t border-white/[0.1]">
                  <button
                    type="button"
                    onClick={() => {
                      setTargetRowForNewGenre(null);
                      setShowAddGenreModal(true);
                    }}
                    className="w-full py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.1] text-xs text-[#3FE0F0] hover:text-white font-medium flex items-center justify-center gap-1.5 transition-colors"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>Add New Primary Genre</span>
                  </button>
                </div>
              </div>

              {/* Sub-genres List for Selected Genre */}
              <div className="bg-black border border-white/[0.1] rounded-[4px] p-3 flex flex-col">
                <div className="flex items-center justify-between pb-2 mb-2 border-b border-white/[0.1] gap-2">
                  <span className="text-xs font-semibold text-white/65 uppercase tracking-wider truncate">
                    {activeManageGenre && genreTaxonomy[activeManageGenre] ? (
                      <>
                        Sub-Genres for <span className="text-white font-bold">{activeManageGenre}</span>
                      </>
                    ) : (
                      'Sub-Genres'
                    )}
                  </span>
                  {selectedMergeSubgenres.length > 0 && (
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="text-[10px] font-mono-tech px-1.5 py-0.5 rounded-[3px] bg-[#3FE0F0]/15 text-[#3FE0F0] border border-[#3FE0F0]/30">
                        {selectedMergeSubgenres.length} selected
                      </span>
                      <button
                        type="button"
                        onClick={clearMergeSelection}
                        className="text-[10px] text-white/55 hover:text-white underline cursor-pointer"
                      >
                        Clear
                      </button>
                    </div>
                  )}
                </div>
                <div className="space-y-1 overflow-y-auto flex-1 pr-1 max-h-[280px]">
                  {!activeManageGenre || !genreTaxonomy[activeManageGenre] ? (
                    <div className="py-10 px-3 text-center text-xs text-white/50 italic">
                      Select or create a primary genre first.
                    </div>
                  ) : (
                    <>
                      {sortSubs(genreTaxonomy[activeManageGenre] || []).map((sg) => {
                        const sgCount =
                          subgenreCounts.get(`${activeManageGenre.toLowerCase()}::${sg.toLowerCase()}`) || 0;
                        const isChecked = selectedMergeSubgenres.includes(sg);
                        return (
                          <div
                            key={sg}
                            className={`group px-2.5 py-1.5 rounded-[4px] text-xs border flex items-center justify-between gap-2 transition-colors ${
                              isChecked
                                ? 'bg-[#3FE0F0]/[0.07] border-[#3FE0F0]/35 text-white'
                                : 'bg-[#0c0d0f] border-white/[0.08] text-white/80'
                            }`}
                          >
                            <div className="flex items-center gap-2 min-w-0 flex-1">
                              <input
                                type="checkbox"
                                className="cf-checkbox"
                                checked={isChecked}
                                aria-label={`Select sub-genre ${sg} under ${activeManageGenre} for merge`}
                                onClick={(e) => e.stopPropagation()}
                                onChange={() => toggleMergeSubgenreSelection(sg)}
                              />
                              <span className="truncate">{sg}</span>
                            </div>
                            <div className="flex items-center gap-1 shrink-0">
                              <span
                                title={`${sgCount} track${sgCount === 1 ? '' : 's'} tagged ${activeManageGenre} - ${sg}`}
                                className={`text-[10px] font-mono-tech px-1.5 py-0.5 rounded-[3px] ${
                                  sgCount === 0
                                    ? 'text-white/35 bg-white/[0.03]'
                                    : 'text-white/70 bg-white/[0.06]'
                                }`}
                              >
                                {sgCount}
                              </span>
                              <button
                                type="button"
                                title={`Edit "${sg}" sub-genre name`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setEditingTaxonomyItem({
                                    type: 'subgenre',
                                    oldName: sg,
                                    parentGenre: activeManageGenre,
                                  });
                                  setEditTaxonomyInput(sg);
                                }}
                                className="opacity-60 group-hover:opacity-100 p-1 hover:text-white hover:bg-white/[0.08] rounded-[3px] transition-all cursor-pointer"
                              >
                                <Pencil className="w-3.5 h-3.5" />
                              </button>
                              <button
                                type="button"
                                title={`Remove "${sg}" from ${activeManageGenre}`}
                                onClick={() => void promptDeleteSubgenre(activeManageGenre, sg)}
                                className="opacity-60 group-hover:opacity-100 p-1 hover:text-red-400 hover:bg-red-500/20 rounded-[3px] transition-all cursor-pointer"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>
                        );
                      })}
                      {genreTaxonomy[activeManageGenre].length === 0 && (
                        <div className="py-6 text-center text-xs text-white/50 italic">
                          No sub-genres defined for {activeManageGenre}.
                        </div>
                      )}
                    </>
                  )}
                </div>
                <div className="pt-3 mt-2 border-t border-white/[0.1]">
                  <button
                    type="button"
                    disabled={!activeManageGenre || !genreTaxonomy[activeManageGenre]}
                    onClick={() => {
                      setSelectedParentGenreForSub(activeManageGenre);
                      setTargetRowForNewSub(null);
                      setShowAddSubgenreModal(true);
                    }}
                    className="w-full py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.1] text-xs text-[#3FE0F0] hover:text-white font-medium flex items-center justify-center gap-1.5 transition-colors disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-[#111214] disabled:hover:text-[#3FE0F0]"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>
                      {activeManageGenre && genreTaxonomy[activeManageGenre]
                        ? `Add Sub-Genre to ${activeManageGenre}`
                        : 'Add Sub-Genre'}
                    </span>
                  </button>
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-4 border-t border-white/[0.1]">
              <button
                type="button"
                onClick={handleResetTaxonomyToDefaults}
                className="text-xs text-white/50 hover:text-white/80 hover:underline transition-colors"
              >
                Reset to Default Taxonomy
              </button>
              <div className="flex items-center gap-2.5">
                {mergeSelectedCount === 0 && (
                  <span className="text-[11px] text-white/45 hidden sm:inline">
                    Check 2+ tags to consolidate, or 1+ to merge cross-tier
                  </span>
                )}
                <button
                  type="button"
                  disabled={mergeSelectedCount === 0}
                  onClick={openMergeTargetPicker}
                  className="hw-btn px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-[#3FE0F0]/15 border border-[#3FE0F0]/50 text-[#3FE0F0] text-xs font-semibold transition-colors flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
                >
                  <GitMerge className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>
                    {mergeSelectedCount > 0
                      ? `Merge Selected (${mergeSelectedCount})…`
                      : 'Merge Selected…'}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={closeManageTaxonomyModal}
                  className="hw-btn px-5 py-2 rounded-[4px] bg-white hover:bg-zinc-200 text-black text-xs font-semibold transition-colors shadow-sm"
                >
                  Done
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Bulk Merge Genres / Subgenres Target Picker Native Modal */}
      <dialog
        ref={mergeDialogRef}
        aria-labelledby="merge-taxonomy-title"
        onCancel={(e) => {
          if (isMergingTaxonomy) {
            e.preventDefault();
            return;
          }
          setShowMergeTaxonomyModal(false);
        }}
        onClose={(e) => {
          e.currentTarget.returnValue = '';
          setShowMergeTaxonomyModal(false);
        }}
        onPointerDown={(e) => {
          if (isMergingTaxonomy) return;
          const r = e.currentTarget.getBoundingClientRect();
          mergePointerDownOutsideRef.current =
            e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
        }}
        onPointerUp={(e) => {
          if (isMergingTaxonomy) return;
          const r = e.currentTarget.getBoundingClientRect();
          const outside =
            e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
          if (mergePointerDownOutsideRef.current && outside) {
            setShowMergeTaxonomyModal(false);
          }
          mergePointerDownOutsideRef.current = false;
        }}
        className="cf-modal"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleConfirmMergeTaxonomy();
          }}
          className="flex flex-col max-h-[85vh]"
        >
          <div className="flex items-center justify-between px-6 py-4 border-b border-white/[0.1]">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-8 h-8 rounded-[4px] bg-[#111214] border border-[#3FE0F0]/35 flex items-center justify-center text-[#3FE0F0] shrink-0">
                <GitMerge className="w-4 h-4" aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <h3 id="merge-taxonomy-title" className="text-base font-semibold text-white truncate">
                  {mergeSelectionTier === 'subgenre'
                    ? `Merge Sub-Genres in "${activeManageGenre}"`
                    : 'Merge Primary Genres'}
                </h3>
                <p className="text-xs text-white/50">
                  Choose the Target (Survivor) tag. Merged sources become permanent aliases so duplicates never return.
                </p>
              </div>
            </div>
            <button
              type="button"
              aria-label="Close merge dialog"
              disabled={isMergingTaxonomy}
              onClick={() => setShowMergeTaxonomyModal(false)}
              className="p-1.5 rounded-[4px] text-white/50 hover:text-white hover:bg-white/[0.08] shrink-0"
            >
              <X className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>

          <div className="p-6 space-y-5 overflow-y-auto flex-1">
            {/* Selected Tags Chips */}
            <div className="space-y-1.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-white/55">
                Selected Tag{mergeSelectedCount === 1 ? '' : 's'} ({mergeSelectedCount})
              </div>
              <div className="flex flex-wrap gap-1.5">
                {mergeSelectionTier === 'genre'
                  ? selectedMergeGenres.map((g) => {
                      const cnt = primaryGenreCounts.get(g.toLowerCase()) || 0;
                      return (
                        <span
                          key={g}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[4px] bg-[#111214] border border-white/[0.12] text-xs text-white"
                        >
                          <span>{g}</span>
                          <span className="font-mono-tech text-[10px] text-white/50">{cnt}</span>
                        </span>
                      );
                    })
                  : selectedMergeSubgenres.map((sg) => {
                      const cnt =
                        subgenreCounts.get(`${activeManageGenre.toLowerCase()}::${sg.toLowerCase()}`) || 0;
                      return (
                        <span
                          key={sg}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[4px] bg-[#111214] border border-white/[0.12] text-xs text-white"
                        >
                          <span>
                            {activeManageGenre} - {sg}
                          </span>
                          <span className="font-mono-tech text-[10px] text-white/50">{cnt}</span>
                        </span>
                      );
                    })}
              </div>
            </div>

            {/* Target (Survivor) Picker Fieldset */}
            <fieldset className="border border-white/[0.1] rounded-[4px] p-4 bg-black/60 space-y-4">
              <legend className="px-2 text-xs font-semibold text-white/80">
                Target (Survivor) Tag
              </legend>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={mergeSelectedCount < 2}
                  aria-pressed={mergeTargetMode === 'selected'}
                  onClick={() => {
                    setMergeTargetMode('selected');
                    if (mergeSelectionTier === 'genre' && selectedMergeGenres.length >= 2) {
                      const fallbackG = selectedMergeGenres.includes(mergeTargetGenre)
                        ? mergeTargetGenre
                        : selectedMergeGenres[0];
                      setMergeTargetGenre(fallbackG);
                      setMergeTargetSubgenre('');
                    } else if (
                      mergeSelectionTier === 'subgenre' &&
                      selectedMergeSubgenres.length >= 2
                    ) {
                      setMergeTargetGenre(activeManageGenre);
                      setMergeTargetSubgenre(
                        selectedMergeSubgenres.includes(mergeTargetSubgenre)
                          ? mergeTargetSubgenre
                          : selectedMergeSubgenres[0]
                      );
                    }
                  }}
                  className={`px-3 py-2 rounded-[4px] border text-left text-xs transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed ${
                    mergeTargetMode === 'selected'
                      ? 'bg-[#3FE0F0]/15 border-[#3FE0F0]/60 text-white font-semibold'
                      : 'bg-[#111214] border-white/[0.1] text-white/65 hover:text-white'
                  }`}
                >
                  <div>Choose from selected tags</div>
                  <div className="text-[10px] text-white/50 font-normal mt-0.5">
                    {mergeSelectedCount < 2
                      ? 'Requires 2+ selected tags'
                      : 'Keep one of the checked tags as survivor'}
                  </div>
                </button>

                <button
                  type="button"
                  aria-pressed={mergeTargetMode === 'existing'}
                  onClick={() => {
                    setMergeTargetMode('existing');
                    if (mergeSelectionTier === 'genre' && selectedMergeGenres.length === 1) {
                      const single = selectedMergeGenres[0];
                      const candG =
                        mergeTargetGenre.toLowerCase() === single.toLowerCase()
                          ? sortedGenreNames.find((g) => g.toLowerCase() !== single.toLowerCase()) ||
                            mergeTargetGenre
                          : mergeTargetGenre;
                      setMergeTargetGenre(candG);
                      const subs = sortSubs(genreTaxonomy[candG] || []);
                      if (!mergeTargetSubgenre || !subs.includes(mergeTargetSubgenre)) {
                        setMergeTargetSubgenre(subs[0] || '');
                      }
                    } else if (mergeSelectionTier === 'subgenre') {
                      const subs = sortSubs(genreTaxonomy[mergeTargetGenre] || []);
                      if (!mergeTargetSubgenre || !subs.includes(mergeTargetSubgenre)) {
                        setMergeTargetSubgenre(subs[0] || '');
                      }
                    }
                  }}
                  className={`px-3 py-2 rounded-[4px] border text-left text-xs transition-colors cursor-pointer ${
                    mergeTargetMode === 'existing'
                      ? 'bg-[#3FE0F0]/15 border-[#3FE0F0]/60 text-white font-semibold'
                      : 'bg-[#111214] border-white/[0.1] text-white/65 hover:text-white'
                  }`}
                >
                  <div>Pick any Primary + Subgenre</div>
                  <div className="text-[10px] text-white/50 font-normal mt-0.5">
                    Supports cross-tier &amp; cross-genre merges
                  </div>
                </button>
              </div>

              {mergeTargetMode === 'selected' ? (
                <div className="space-y-3">
                  <div className="flex flex-wrap gap-2">
                    {mergeSelectionTier === 'genre'
                      ? selectedMergeGenres.map((g) => {
                          const isTarget = mergeTargetGenre === g;
                          return (
                            <button
                              key={g}
                              type="button"
                              aria-pressed={isTarget}
                              onClick={() => {
                                setMergeTargetGenre(g);
                                if (
                                  mergeTargetSubgenre &&
                                  !(genreTaxonomy[g] || []).includes(mergeTargetSubgenre)
                                ) {
                                  setMergeTargetSubgenre('');
                                }
                              }}
                              className={`px-3 py-1.5 rounded-[4px] text-xs border transition-colors cursor-pointer ${
                                isTarget
                                  ? 'bg-white text-black border-white font-semibold'
                                  : 'bg-[#111214] text-white/75 border-white/[0.12] hover:border-[#3FE0F0]/50'
                              }`}
                            >
                              {g} ({primaryGenreCounts.get(g.toLowerCase()) || 0})
                            </button>
                          );
                        })
                      : selectedMergeSubgenres.map((sg) => {
                          const isTarget =
                            mergeTargetGenre === activeManageGenre && mergeTargetSubgenre === sg;
                          const cnt =
                            subgenreCounts.get(
                              `${activeManageGenre.toLowerCase()}::${sg.toLowerCase()}`
                            ) || 0;
                          return (
                            <button
                              key={sg}
                              type="button"
                              aria-pressed={isTarget}
                              onClick={() => {
                                setMergeTargetGenre(activeManageGenre);
                                setMergeTargetSubgenre(sg);
                              }}
                              className={`px-3 py-1.5 rounded-[4px] text-xs border transition-colors cursor-pointer ${
                                isTarget
                                  ? 'bg-white text-black border-white font-semibold'
                                  : 'bg-[#111214] text-white/75 border-white/[0.12] hover:border-[#3FE0F0]/50'
                              }`}
                            >
                              {sg} ({cnt})
                            </button>
                          );
                        })}
                  </div>

                  {mergeSelectionTier === 'genre' && (
                    <div className="space-y-1.5">
                      <label
                        htmlFor="merge-selected-subgenre-behavior"
                        className="block text-xs font-medium text-white/70"
                      >
                        Sub-Genre Handling under "{mergeTargetGenre}"
                      </label>
                      <select
                        id="merge-selected-subgenre-behavior"
                        value={mergeTargetSubgenre}
                        onChange={(e) => setMergeTargetSubgenre(e.target.value)}
                        className="w-full h-9 rounded-[4px] bg-[#111214] border border-white/[0.14] px-3 text-xs text-white focus:outline-none focus:border-[#3FE0F0]"
                      >
                        <option value="">
                          Preserve &amp; migrate child sub-genres (deduplicated)
                        </option>
                        {sortSubs(genreTaxonomy[mergeTargetGenre] || []).map((sg) => (
                          <option key={sg} value={sg}>
                            Flatten all tracks into "{mergeTargetGenre} - {sg}"
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <label
                      htmlFor="merge-target-primary"
                      className="block text-xs font-medium text-white/70"
                    >
                      Target Primary Genre
                    </label>
                    <select
                      id="merge-target-primary"
                      value={mergeTargetGenre}
                      onChange={(e) => {
                        const nextG = e.target.value;
                        setMergeTargetGenre(nextG);
                        const subs = sortSubs(genreTaxonomy[nextG] || []);
                        if (mergeSelectionTier === 'genre') {
                          setMergeTargetSubgenre(subs[0] || '');
                        } else {
                          const filteredSubs =
                            selectedMergeSubgenres.length === 1 &&
                            nextG.toLowerCase() === activeManageGenre.toLowerCase()
                              ? subs.filter(
                                  (s) => s.toLowerCase() !== selectedMergeSubgenres[0].toLowerCase()
                                )
                              : subs;
                          setMergeTargetSubgenre(filteredSubs[0] || subs[0] || '');
                        }
                      }}
                      className="w-full h-9 rounded-[4px] bg-[#111214] border border-white/[0.14] px-3 text-xs text-white focus:outline-none focus:border-[#3FE0F0]"
                    >
                      {sortedGenreNames
                        .filter((g) => {
                          if (
                            mergeSelectionTier === 'genre' &&
                            selectedMergeGenres.length === 1 &&
                            g.toLowerCase() === selectedMergeGenres[0].toLowerCase()
                          ) {
                            return false;
                          }
                          return true;
                        })
                        .map((g) => (
                          <option key={g} value={g}>
                            {g}
                          </option>
                        ))}
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="merge-target-subgenre"
                      className="block text-xs font-medium text-white/70"
                    >
                      Target Sub-Genre
                    </label>
                    <select
                      id="merge-target-subgenre"
                      value={mergeTargetSubgenre}
                      onChange={(e) => setMergeTargetSubgenre(e.target.value)}
                      className="w-full h-9 rounded-[4px] bg-[#111214] border border-white/[0.14] px-3 text-xs text-white focus:outline-none focus:border-[#3FE0F0]"
                    >
                      {mergeSelectionTier === 'genre' && (
                        <option value="">
                          Preserve &amp; migrate child sub-genres (deduplicated)
                        </option>
                      )}
                      {sortSubs(genreTaxonomy[mergeTargetGenre] || [])
                        .filter((sg) => {
                          if (
                            mergeSelectionTier === 'subgenre' &&
                            selectedMergeSubgenres.length === 1 &&
                            mergeTargetGenre.toLowerCase() === activeManageGenre.toLowerCase() &&
                            sg.toLowerCase() === selectedMergeSubgenres[0].toLowerCase()
                          ) {
                            return false;
                          }
                          return true;
                        })
                        .map((sg) => (
                          <option key={sg} value={sg}>
                            {sg}
                          </option>
                        ))}
                    </select>
                  </div>
                </div>
              )}
            </fieldset>

            {/* Live Impact Preview Confirmation Banner */}
            <div
              aria-live="polite"
              className="p-4 rounded-[4px] bg-amber-500/10 border border-amber-500/30 space-y-2.5 text-xs"
            >
              {mergePreviewLoading ? (
                <div className="flex items-center gap-2 text-white/70">
                  <RefreshCw className="w-4 h-4 animate-spin text-[#3FE0F0]" aria-hidden="true" />
                  <span>Calculating live track impact…</span>
                </div>
              ) : mergePreview && mergePreview.valid ? (
                <>
                  <div className="flex items-start gap-2 text-amber-200 font-medium leading-relaxed">
                    <ArrowRight className="w-4 h-4 text-[#3FE0F0] shrink-0 mt-0.5" aria-hidden="true" />
                    <span>
                      {mergePreview.preserve_subgenres ? (
                        <>
                          This will reassign{' '}
                          <strong className="text-white">{mergePreview.affected_tracks}</strong>{' '}
                          track{mergePreview.affected_tracks === 1 ? '' : 's'} from [
                          <strong className="text-white">
                            {mergePreview.source_labels.join(', ')}
                          </strong>
                          ] into [<strong className="text-[#3FE0F0]">{mergePreview.target_genre}</strong>]
                          {mergePreview.migrated_subgenres.length > 0 && (
                            <>
                              {' '}
                              (migrating{' '}
                              <strong className="text-white">
                                {mergePreview.migrated_subgenres.length}
                              </strong>{' '}
                              child sub-genre{mergePreview.migrated_subgenres.length === 1 ? '' : 's'}
                              {mergePreview.deduplicated_subgenres.length > 0
                                ? `, deduplicating ${mergePreview.deduplicated_subgenres.length}`
                                : ''}
                              )
                            </>
                          )}{' '}
                          and remove the merged source tag
                          {mergePreview.source_labels.length === 1 ? '' : 's'}.
                        </>
                      ) : (
                        <>
                          This will reassign{' '}
                          <strong className="text-white">{mergePreview.affected_tracks}</strong>{' '}
                          track{mergePreview.affected_tracks === 1 ? '' : 's'} from [
                          <strong className="text-white">
                            {mergePreview.source_labels.join(', ')}
                          </strong>
                          ] into [
                          <strong className="text-[#3FE0F0]">
                            {mergePreview.target_genre} - {mergePreview.target_subgenre}
                          </strong>
                          ] and remove the merged source tag
                          {mergePreview.source_labels.length === 1 ? '' : 's'}.
                        </>
                      )}
                    </span>
                  </div>

                  {mergePreview.migrated_subgenres.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 pl-6">
                      <span className="text-[11px] text-white/55">Migrating sub-genres:</span>
                      {mergePreview.migrated_subgenres.slice(0, 6).map((ms) => (
                        <span
                          key={ms}
                          className="text-[10px] font-mono-tech px-1.5 py-0.5 rounded-[3px] bg-black/60 border border-white/[0.1] text-white/80"
                        >
                          {ms}
                        </span>
                      ))}
                      {mergePreview.migrated_subgenres.length > 6 && (
                        <span className="text-[10px] text-white/50">
                          +{mergePreview.migrated_subgenres.length - 6} more
                        </span>
                      )}
                    </div>
                  )}

                  <div className="text-[11px] text-[#3FE0F0]/90 pl-6">
                    Alias protection: Future CSV imports &amp; AI track suggestions matching [
                    {mergePreview.source_labels.join(', ')}] will automatically resolve to{' '}
                    {mergePreview.preserve_subgenres
                      ? mergePreview.target_genre
                      : `${mergePreview.target_genre} - ${mergePreview.target_subgenre}`}
                    .
                  </div>

                  {mergePreview.tracks_sample.length > 0 && (
                    <div className="pl-6 pt-1">
                      <div className="p-2 rounded-[3px] bg-black/70 border border-white/[0.08] font-mono-tech text-[11px] text-white/65 space-y-0.5">
                        {mergePreview.tracks_sample.slice(0, 3).map((sample, idx) => (
                          <div key={idx} className="truncate">
                            • {sample}
                          </div>
                        ))}
                        {mergePreview.affected_tracks > 3 && (
                          <div className="text-[10px] text-white/45">
                            + {mergePreview.affected_tracks - 3} more track
                            {mergePreview.affected_tracks - 3 === 1 ? '' : 's'}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </>
              ) : (
                <div className="text-white/60">
                  Select a target different from the source tag(s) to preview the merge impact.
                </div>
              )}
            </div>
          </div>

          <div className="flex items-center justify-end gap-2.5 px-6 py-4 border-t border-white/[0.1]">
            <button
              type="button"
              autoFocus
              disabled={isMergingTaxonomy}
              onClick={() => setShowMergeTaxonomyModal(false)}
              className="px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.12] text-white/75 hover:text-white text-xs font-medium transition-colors cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!mergePreview?.valid || isMergingTaxonomy || mergePreviewLoading}
              className="hw-btn px-5 py-2 rounded-[4px] bg-white hover:bg-zinc-200 text-black text-xs font-semibold disabled:opacity-40 transition-colors flex items-center gap-1.5 shadow-sm cursor-pointer"
            >
              {isMergingTaxonomy ? (
                <>
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                  <span>Merging…</span>
                </>
              ) : (
                <>
                  <GitMerge className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>
                    {mergePreview && mergePreview.affected_tracks > 0
                      ? `Merge & Reassign ${mergePreview.affected_tracks} Track${mergePreview.affected_tracks === 1 ? '' : 's'}`
                      : 'Confirm Merge'}
                  </span>
                </>
              )}
            </button>
          </div>
        </form>
      </dialog>

      {/* Edit Existing Genre or Sub-Genre Modal */}
      {editingTaxonomyItem && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget && !isRenamingTaxonomy) {
              setEditingTaxonomyItem(null);
            }
          }}
          className="fixed inset-0 z-[80] flex items-center justify-center p-4 bg-black/85 backdrop-blur-md cursor-pointer"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="edit-taxonomy-title"
            onClick={(e) => e.stopPropagation()}
            className="bg-[#0c0d0f] border border-white/[0.1] rounded-[4px] p-6 max-w-md w-full shadow-2xl space-y-4 cursor-default"
          >
            <div className="flex items-center justify-between pb-3 border-b border-white/[0.1]">
              <div className="flex items-center gap-2">
                <Pencil className="w-4 h-4 text-[#3FE0F0]" />
                <h3 id="edit-taxonomy-title" className="text-base font-semibold text-white">
                  {editingTaxonomyItem.type === 'genre'
                    ? `Rename Genre "${editingTaxonomyItem.oldName}"`
                    : `Rename Sub-Genre "${editingTaxonomyItem.oldName}"`}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setEditingTaxonomyItem(null)}
                className="p-1 rounded-[4px] text-white/50 hover:text-white hover:bg-white/[0.08]"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <p className="text-xs text-white/50">
              {editingTaxonomyItem.type === 'genre'
                ? 'Renaming this genre will update your taxonomy, all matching tracks in CrateForge, and your Serato crates.'
                : `Renaming this sub-genre under "${editingTaxonomyItem.parentGenre}" will update your taxonomy, all matching tracks, and your Serato crates.`}
            </p>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleConfirmRenameTaxonomy();
              }}
              className="space-y-4"
            >
              <div>
                <label
                  htmlFor="edit-taxonomy-name-input"
                  className="block text-xs font-medium text-white/65 mb-1.5"
                >
                  New {editingTaxonomyItem.type === 'genre' ? 'Genre' : 'Sub-Genre'} Name
                </label>
                <input
                  id="edit-taxonomy-name-input"
                  type="text"
                  autoFocus
                  value={editTaxonomyInput}
                  onChange={(e) => setEditTaxonomyInput(e.target.value)}
                  placeholder="Enter new name..."
                  className="w-full h-10 rounded-[4px] bg-black border border-white/[0.12] px-3 text-xs text-white placeholder:text-white/40 focus:outline-none focus:border-[#3FE0F0]"
                />
              </div>

              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  disabled={isRenamingTaxonomy}
                  onClick={() => setEditingTaxonomyItem(null)}
                  className="px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.12] text-white/65 hover:text-white text-xs font-medium transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={
                    isRenamingTaxonomy ||
                    !editTaxonomyInput.trim() ||
                    editTaxonomyInput.trim() === editingTaxonomyItem.oldName
                  }
                  className="hw-btn px-4 py-2 rounded-[4px] bg-white hover:bg-zinc-200 text-black text-xs font-semibold disabled:opacity-40 transition-colors flex items-center gap-1.5 shadow-sm"
                >
                  {isRenamingTaxonomy ? (
                    <>
                      <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      <span>Renaming…</span>
                    </>
                  ) : (
                    <span>Save Changes</span>
                  )}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Delete Genre / Sub-Genre Warning Modal */}
      {deleteConfirmItem && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setDeleteConfirmItem(null);
            }
          }}
          className="fixed inset-0 z-[70] flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm cursor-pointer"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-taxonomy-title"
            onClick={(e) => e.stopPropagation()}
            className="bg-[#0c0d0f] border border-white/[0.1] rounded-[4px] p-6 max-w-md w-full shadow-2xl space-y-4 cursor-default"
          >
            <div className="flex items-start gap-3">
              <div
                className={`w-10 h-10 rounded-[4px] flex items-center justify-center shrink-0 ${
                  deleteUsageCount > 0
                    ? 'bg-amber-500/15 text-amber-400 border border-amber-500/30'
                    : 'bg-red-500/15 text-red-400 border border-red-500/30'
                }`}
              >
                {deleteUsageCount > 0 ? (
                  <AlertTriangle className="w-5 h-5" />
                ) : (
                  <Trash2 className="w-5 h-5" />
                )}
              </div>
              <div className="space-y-1">
                <h3 id="delete-taxonomy-title" className="text-base font-semibold text-white">
                  {deleteConfirmItem.type === 'genre'
                    ? `Remove Genre "${deleteConfirmItem.genre}"?`
                    : `Remove Sub-Genre "${deleteConfirmItem.subgenre}"?`}
                </h3>
                <p className="text-xs text-white/50">
                  {deleteConfirmItem.type === 'genre'
                    ? 'This will remove this genre from your active selection taxonomy.'
                    : `Under primary genre "${deleteConfirmItem.genre}".`}
                </p>
              </div>
            </div>

            {deleteUsageLoading ? (
              <div className="py-4 text-center text-xs text-white/50 flex items-center justify-center gap-2">
                <RefreshCw className="w-4 h-4 animate-spin text-[#3FE0F0]" />
                <span>Checking library track usage…</span>
              </div>
            ) : deleteUsageCount > 0 ? (
              <div className="p-3.5 rounded-[4px] bg-amber-500/10 border border-amber-500/30 space-y-2 text-xs">
                <div className="font-semibold text-amber-300 flex items-center gap-1.5">
                  <AlertTriangle className="w-4 h-4 shrink-0 text-amber-400" />
                  <span>
                    Warning: {deleteUsageCount} track{deleteUsageCount > 1 ? 's' : ''} currently tagged with this {deleteConfirmItem.type === 'genre' ? 'genre' : 'sub-genre'}
                  </span>
                </div>
                <p className="text-white/65 text-[11px] leading-relaxed">
                  Deleting this label removes it from your selectable list for future tracks.
                </p>
                <div className="p-2 rounded-[3px] bg-black border border-white/[0.08] font-mono text-[11px] text-white/65">
                  <div className="text-white/50 text-[10px] uppercase tracking-wider mb-1">
                    Existing Tracks Preserved (sample):
                  </div>
                  {deleteUsageTracks.slice(0, 3).map((t, idx) => (
                    <div key={idx} className="truncate text-white/80">
                      • {t}
                    </div>
                  ))}
                  {deleteUsageCount > 3 && (
                    <div className="text-white/50 text-[10px] mt-0.5">
                      + {deleteUsageCount - 3} more track{deleteUsageCount - 3 > 1 ? 's' : ''}
                    </div>
                  )}
                </div>
                <div className="text-[#3FE0F0] text-[11px] font-medium flex items-center gap-1 pt-1">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  <span>Existing tracks and Serato crates will remain completely unchanged.</span>
                </div>
              </div>
            ) : (
              <div className="p-3.5 rounded-[4px] bg-[#111214] border border-white/[0.1] text-xs text-white/65 space-y-1">
                <p>No tracks in your active library currently use this label.</p>
                <p className="text-white/50 text-[11px]">
                  It will be safely removed from your selectable genre and sub-genre lists.
                </p>
              </div>
            )}

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setDeleteConfirmItem(null)}
                className="px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.12] text-white/65 hover:text-white text-xs font-medium transition-colors"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={executeDeleteTaxonomyItem}
                className="hw-btn px-4 py-2 rounded-[4px] bg-red-600 hover:bg-red-500 text-white text-xs font-semibold transition-colors flex items-center gap-1.5"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>Remove from List</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Remove Track / Batch Removal / Clear Library Confirmation Modal */}
      {deleteTrackModal && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget && !isDeletingTracks) {
              setDeleteTrackModal(null);
            }
          }}
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm animate-in fade-in cursor-pointer"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-track-modal-title"
            onClick={(e) => e.stopPropagation()}
            className="bg-[#0c0d0f] border border-white/[0.1] rounded-[4px] p-6 max-w-md w-full shadow-2xl space-y-4 cursor-default"
          >
            <div className="flex items-start gap-3.5">
              <div className="w-10 h-10 rounded-[4px] bg-red-500/15 text-red-400 border border-red-500/30 flex items-center justify-center shrink-0">
                <Trash2 className="w-5 h-5" />
              </div>
              <div className="space-y-1">
                <h3 id="delete-track-modal-title" className="font-display text-base font-bold text-white">
                  {deleteTrackModal.type === 'single'
                    ? 'Remove Track from Library?'
                    : deleteTrackModal.type === 'batch'
                    ? `Remove ${deleteTrackModal.count} Tracks from Library?`
                    : 'Clear Entire CrateForge Library?'}
                </h3>
                <p className="text-xs text-white/50 leading-relaxed">
                  {deleteTrackModal.type === 'single' && deleteTrackModal.track ? (
                    <>
                      <span className="text-white/80 font-medium">"{deleteTrackModal.track.artist} — {deleteTrackModal.track.title}"</span> will be removed from your CrateForge library and Serato crates.
                    </>
                  ) : deleteTrackModal.type === 'batch' ? (
                    <>
                      <span className="text-white/80 font-medium">{deleteTrackModal.count} selected tracks</span> will be removed from your CrateForge library and Serato crates.
                    </>
                  ) : (
                    <>
                      All <span className="text-white/80 font-medium">{deleteTrackModal.count} tracks</span> will be removed from your CrateForge library and Serato crates, resetting your library to an empty state.
                    </>
                  )}
                </p>
                <div className="pt-2 text-[11px] text-[#3FE0F0] font-mono-tech flex items-center gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                  <span>Audio files on your Mac will NOT be deleted or moved.</span>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-end gap-2.5 pt-3 border-t border-white/[0.1]">
              <button
                type="button"
                onClick={() => setDeleteTrackModal(null)}
                disabled={isDeletingTracks}
                className="px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.12] text-xs text-white/65 hover:text-white font-medium transition-colors"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmDelete()}
                disabled={isDeletingTracks}
                className="px-4 py-2 rounded-[4px] bg-red-600 hover:bg-red-500 text-white text-xs font-semibold flex items-center gap-1.5 transition-colors shadow-lg shadow-red-950/50"
              >
                {isDeletingTracks ? (
                  <>
                    <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                    <span>Removing…</span>
                  </>
                ) : (
                  <>
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>
                      {deleteTrackModal.type === 'single'
                        ? 'Remove Track'
                        : deleteTrackModal.type === 'batch'
                        ? `Remove ${deleteTrackModal.count} Tracks`
                        : 'Clear Library'}
                    </span>
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Batch Label Genre & Sub-Genre Modal */}
      {showBatchLabelModal && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget && !isApplyingBatchLabel) {
              setShowBatchLabelModal(false);
            }
          }}
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm cursor-pointer"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="batch-label-title"
            onClick={(e) => e.stopPropagation()}
            className="bg-[#0c0d0f] border border-white/[0.1] rounded-[4px] p-6 max-w-lg w-full shadow-2xl space-y-5 cursor-default"
          >
            <div className="flex items-start justify-between">
              <div>
                <div className="flex items-center gap-2">
                  <div className="w-8 h-8 rounded-[4px] bg-[#111214] border border-[#3FE0F0]/30 flex items-center justify-center text-[#3FE0F0]">
                    <SlidersHorizontal className="w-4 h-4" />
                  </div>
                  <h3 id="batch-label-title" className="text-base font-bold text-white">
                    Batch Label Genre &amp; Sub-Genre
                  </h3>
                </div>
        <p className="text-xs text-white/50 mt-1.5 leading-relaxed">
          Assign genre and sub-genre to all{' '}
          <span className="text-white font-semibold">
            {batchLabelTarget === 'streaming' ? streamSelectedCount : selectedLibraryCount} selected{' '}
            {batchLabelTarget === 'streaming' ? 'streaming ' : ''}tracks
          </span>{' '}
          simultaneously. CrateForge will update your Serato crates{' '}
          {batchLabelTarget === 'streaming'
            ? 'and write genre metadata to Serato streaming.'
            : 'and move tagged tracks from Queue into Done.'}
        </p>
      </div>
      <button
        type="button"
        onClick={() => setShowBatchLabelModal(false)}
        className="text-white/50 hover:text-white p-1 rounded-[4px] hover:bg-white/[0.08] transition-colors"
      >
        <X className="w-4 h-4" />
      </button>
    </div>

    {/* Selected Tracks Preview Chip List */}
    <div className="space-y-1.5">
      <div className="text-[11px] font-medium text-white/50 flex items-center justify-between">
        <span>
          Selected Tracks ({batchLabelTarget === 'streaming' ? streamSelectedCount : selectedLibraryCount}):
        </span>
        <span className="font-mono-tech text-[10px] text-white/50">All will be tagged and crated</span>
      </div>
      <div className="max-h-28 overflow-y-auto p-2.5 rounded-[4px] bg-black border border-white/[0.08] space-y-1.5">
        {(batchLabelTarget === 'streaming'
          ? streamBrowserTracks
              .filter((st) => selectedStreamKeys[st.cloud_id])
              .map((st) => ({
                id: st.cloud_id,
                title: st.title,
                artist: st.artist,
                label:
                  streamDraftTags[st.cloud_id]?.genre || st.current_serato_genre
                    ? `${streamDraftTags[st.cloud_id]?.genre || st.proposed_genre} / ${
                        streamDraftTags[st.cloud_id]?.subgenre || st.proposed_subgenre
                      }`
                    : 'Untagged',
              }))
          : tracks
              .filter((t) => selectedLibraryIds[t.id])
              .map((t) => ({
                id: String(t.id),
                title: t.title,
                artist: t.artist,
                label: t.genre ? `${t.genre} / ${t.subgenre}` : 'Untagged',
              }))
        ).map((row) => (
          <div key={row.id} className="text-xs text-white/65 flex items-center justify-between truncate">
            <span className="truncate">
              🎵 <span className="text-white font-medium">{row.title}</span>{' '}
              {row.artist ? `· ${row.artist}` : ''}
            </span>
            <span className="text-[10px] font-mono-tech text-white/50 shrink-0 ml-2">{row.label}</span>
          </div>
        ))}
      </div>
    </div>

            {/* Primary Genre Selection */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <label htmlFor="batch-primary-genre" className="text-xs font-semibold text-white/80">
                  Primary Genre
                </label>
                <button
                  type="button"
                  onClick={() => {
                    setTargetRowForNewGenre('batch');
                    setShowAddGenreModal(true);
                  }}
                  className="text-[11px] text-[#3FE0F0] hover:underline font-medium"
                >
                  + Add New Genre
                </button>
              </div>
              <select
                id="batch-primary-genre"
                value={batchGenre}
                onChange={(e) => {
                  const g = e.target.value;
                  setBatchGenre(g);
                  const firstSub = sortSubs(genreTaxonomy[g] || REFERENCE_GENRE_TAXONOMY[g] || [])[0] || '';
                  setBatchSubgenre(firstSub);
                }}
                className="w-full px-3.5 py-2.5 rounded-[4px] bg-black border border-white/[0.12] text-xs text-white focus:outline-none focus:border-[#3FE0F0] transition-colors"
              >
                {sortedGenreNames.length === 0 && !batchGenre && (
                  <option value="">No primary genres yet — click &quot;+ Add New Genre&quot;</option>
                )}
                {batchGenre && !sortedGenreNames.includes(batchGenre) && (
                  <option value={batchGenre}>{batchGenre}</option>
                )}
                {sortedGenreNames.map((g) => (
                  <option key={g} value={g}>
                    {g}
                  </option>
                ))}
              </select>
            </div>

            {/* Dependent Sub-Genre Dropdown & Quick Pills */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <label htmlFor="batch-subgenre" className="text-xs font-semibold text-white/80">
                  Sub-Genre (Writes Serato Genre: {batchGenre ? `${batchGenre} - ${batchSubgenre || 'None'}` : 'None'})
                </label>
              </div>
              {(() => {
                const baseBatchSubs =
                  genreTaxonomy[batchGenre] ||
                  (batchGenre ? REFERENCE_GENRE_TAXONOMY[batchGenre] || [] : []);
                const batchSubOptions = sortSubs(
                  batchSubgenre && !baseBatchSubs.includes(batchSubgenre)
                    ? [...baseBatchSubs, batchSubgenre]
                    : baseBatchSubs
                );
                return (
                  <>
                    <select
                      id="batch-subgenre"
                      value={batchSubgenre}
                      onChange={(e) => setBatchSubgenre(e.target.value)}
                      className="w-full px-3.5 py-2.5 rounded-[4px] bg-black border border-white/[0.12] text-xs text-white focus:outline-none focus:border-[#3FE0F0] transition-colors"
                    >
                      {batchSubOptions.length === 0 && (
                        <option value="">
                          {batchGenre ? 'No sub-genres defined' : 'Create a primary genre first'}
                        </option>
                      )}
                      {batchSubOptions.map((sg) => (
                        <option key={sg} value={sg}>
                          {sg}
                        </option>
                      ))}
                    </select>
                    <div className="grid grid-cols-2 gap-1.5 max-h-36 overflow-y-auto pr-1">
                      {batchSubOptions.map((sg) => (
                        <button
                          key={sg}
                          type="button"
                          onClick={() => setBatchSubgenre(sg)}
                          className={`py-2 px-3 rounded-[4px] text-xs text-left border transition-all truncate cursor-pointer ${
                            batchSubgenre === sg
                              ? 'bg-white text-black font-semibold border-white shadow-sm'
                              : 'bg-[#111214] text-white/65 border-white/[0.12] hover:border-[#3FE0F0]/40 hover:text-white'
                          }`}
                        >
                          {sg}
                        </button>
                      ))}
                    </div>
                  </>
                );
              })()}
            </div>

            {/* Serato Crate Notice */}
            <div className="p-3 rounded-[4px] bg-black border border-white/[0.1] text-[11px] text-white/50 font-mono-tech space-y-1">
              <div className="text-white/65 font-semibold">Serato Subcrate Target:</div>
              <div className="text-[#3FE0F0] truncate">
                ~/Music/_Serato_/Subcrates/{batchGenre || 'Genre'}%%{batchSubgenre || 'Subgenre'}.crate
              </div>
            </div>

            {/* Actions */}
            <div className="flex items-center justify-end gap-2.5 pt-2 border-t border-white/[0.1]">
              <button
                type="button"
                onClick={() => setShowBatchLabelModal(false)}
                disabled={isApplyingBatchLabel}
                className="px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.12] text-xs text-white/65 hover:text-white transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmBatchLabel()}
                disabled={isApplyingBatchLabel || !batchGenre}
                className="hw-btn px-5 py-2.5 rounded-[4px] bg-white hover:bg-zinc-200 text-black text-xs font-semibold transition-all shadow-lg flex items-center gap-2 disabled:opacity-50 cursor-pointer"
              >
                {isApplyingBatchLabel ? (
                  <>
                    <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                    <span>
                      Applying to {batchLabelTarget === 'streaming' ? streamSelectedCount : selectedLibraryCount} Tracks…
                    </span>
                  </>
                ) : (
                  <>
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    <span>
                      Apply &amp; Route {batchLabelTarget === 'streaming' ? streamSelectedCount : selectedLibraryCount} Tracks
                    </span>
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Track-by-Track Smart Vibe Suggestions Modal */}
      {showSmartSuggestModal && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget && !isApplyingBatchSuggestions) {
              setShowSmartSuggestModal(false);
            }
          }}
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm cursor-pointer"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="smart-suggest-modal-title"
            onClick={(e) => e.stopPropagation()}
            className="bg-[#0c0d0f] border border-white/[0.1] rounded-[4px] p-6 max-w-2xl w-full shadow-2xl space-y-4 cursor-default max-h-[85vh] flex flex-col"
          >
            <div className="flex items-start justify-between">
              <div>
                <div className="flex items-center gap-2">
                  <div className="w-8 h-8 rounded-[4px] bg-[#111214] border border-[#3FE0F0]/30 flex items-center justify-center text-[#3FE0F0]">
                    <Sparkles className="w-4 h-4" />
                  </div>
                  <h3 id="smart-suggest-modal-title" className="text-base font-bold text-white">
                    Track-Specific Vibe &amp; Sound Suggestions
                  </h3>
                </div>
                <p className="text-xs text-white/50 mt-1.5 leading-relaxed">
                  Each selected track is analyzed individually by its groove, audio sound profile, playlists &amp; track context — so artists with multiple styles never get lumped into one genre.
                </p>
              </div>
              <button
                type="button"
                disabled={isApplyingBatchSuggestions}
                onClick={() => setShowSmartSuggestModal(false)}
                className="text-white/50 hover:text-white p-1 rounded-[4px] hover:bg-white/[0.08] transition-colors"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto space-y-2.5 pr-1">
              {isRunningBatchSuggest ? (
                <div className="py-12 flex flex-col items-center justify-center gap-3 text-white/50 text-xs font-mono-tech">
                  <RefreshCw className="w-6 h-6 animate-spin text-[#3FE0F0]" />
                  <span>Analyzing individual track grooves, spectral feel &amp; context…</span>
                </div>
              ) : (
                batchSuggestItems.map((entry, rowIdx) => {
                  const sugs = entry.response?.suggestions || [];
                  const activeSug = sugs[entry.selectedIdx];
                  return (
                    <div
                      key={entry.track.id}
                      className={`rounded-[4px] p-3.5 border transition-colors ${
                        entry.approved
                          ? 'bg-[#111214] border-white/[0.1]'
                          : 'bg-black border-white/[0.06] opacity-60'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <label className="flex items-start gap-2.5 cursor-pointer flex-1 min-w-0">
                          <input
                            type="checkbox"
                            checked={entry.approved}
                            onChange={(e) =>
                              setBatchSuggestItems((prev) =>
                                prev.map((it, i) =>
                                  i === rowIdx ? { ...it, approved: e.target.checked } : it
                                )
                              )
                            }
                            className="mt-1 accent-[#3FE0F0] text-[#3FE0F0] cursor-pointer"
                          />
                          <div className="min-w-0">
                            <div className="text-xs font-bold text-white truncate">
                              {entry.track.title}{' '}
                              <span className="text-white/50 font-normal">
                                — {entry.track.artist}
                              </span>
                            </div>
                            <div className="text-[11px] font-mono-tech text-[#3FE0F0] mt-0.5">
                              {entry.response?.track_vibe_summary}
                            </div>
                          </div>
                        </label>
                        {activeSug && (
                          <span className="text-[11px] font-mono-tech text-[#3FE0F0] shrink-0">
                            {Math.round(activeSug.confidence * 100)}% fit
                          </span>
                        )}
                      </div>

                      {sugs.length > 0 && (
                        <div className="mt-2.5 pl-6 space-y-1.5">
                          <div className="flex flex-wrap gap-1.5">
                            {sugs.map((s, sIdx) => (
                              <button
                                key={`${s.genre}-${s.subgenre}-${sIdx}`}
                                type="button"
                                onClick={() =>
                                  setBatchSuggestItems((prev) =>
                                    prev.map((it, i) =>
                                      i === rowIdx
                                        ? { ...it, selectedIdx: sIdx, approved: true }
                                        : it
                                    )
                                  )
                                }
                                className={`px-2.5 py-1 rounded-[4px] text-[11px] font-medium border transition-colors flex items-center gap-1.5 cursor-pointer ${
                                  entry.selectedIdx === sIdx
                                    ? 'bg-white text-black border-white font-bold'
                                    : 'bg-black text-white/65 border-white/[0.1] hover:border-[#3FE0F0]/40'
                                }`}
                              >
                                <span>
                                  {s.genre} / {s.subgenre}
                                </span>
                                {s.is_fusion && (
                                  <span className="text-[9px] uppercase opacity-75">· Fusion</span>
                                )}
                              </button>
                            ))}
                          </div>
                          {activeSug?.reason && (
                            <div className="text-[11px] text-white/50 leading-snug">
                              {activeSug.reason}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>

            <div className="flex items-center justify-between pt-3 border-t border-white/[0.1]">
              <div className="text-[11px] text-white/50 font-mono-tech">
                {batchSuggestItems.filter((i) => i.approved).length} of {batchSuggestItems.length} tracks checked for routing
              </div>
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  disabled={isApplyingBatchSuggestions}
                  onClick={() => setShowSmartSuggestModal(false)}
                  className="px-4 py-2 rounded-[4px] bg-[#111214] hover:bg-white/[0.08] border border-white/[0.12] text-xs text-white/65 hover:text-white transition-colors cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={
                    isRunningBatchSuggest ||
                    isApplyingBatchSuggestions ||
                    batchSuggestItems.filter((i) => i.approved).length === 0
                  }
                  onClick={() => void handleApplyBatchSuggestions()}
                  className="hw-btn px-5 py-2.5 rounded-[4px] bg-white hover:bg-zinc-200 text-black text-xs font-semibold transition-all shadow-lg flex items-center gap-2 disabled:opacity-50 cursor-pointer"
                >
                  {isApplyingBatchSuggestions ? (
                    <>
                      <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      <span>Routing Approved…</span>
                    </>
                  ) : (
                    <>
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>
                        Apply &amp; Route ({batchSuggestItems.filter((i) => i.approved).length})
                      </span>
                    </>
                  )}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
