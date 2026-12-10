# CrateForge

**CrateForge** is a local macOS DJ library manager, harmonic crate builder, and automated speech-safety companion built for **Serato DJ Pro**.

---

## Features

- **Library & Smart Crate Management:** Organize local tracks and streaming libraries with a 20-genre taxonomy, Camelot key filtering, instant search, and native Serato sub-crate synchronization while preserving existing cue points, loops, and beatgrids (`GEOB` / `Serato Markers2` safe).
- **Ingest & Route:** Drop MP3, AIFF, WAV, FLAC, or M4A downloads to classify and route tracks cleanly into organized genre/sub-genre folders, `.m3u8` playlists, and native `.crate` files without re-encoding audio.
- **AI Set Builder:** Describe a set in plain English (BPM range, Camelot key, energy arc, and vibe) using either the built-in offline engine or your own optional cloud API key, preview harmonic transitions, and export directly to Serato.
- **Audio Vetter (Speech Safety & Explicit Tagging):** Batch-scan local tracks overnight with **Fast Mode** (`faster-whisper`) or **Deep Vocal-Isolation** (`demucs`), configurable **Clean Clarity Threshold**, macOS sleep prevention, customizable blocklist words, live telemetry, and one-click `[Clean]` / `[Clean-P]` overrides written straight to ID3 & Serato titles.
- **Streaming Sync & Backup/Restore:** Browse saved Serato playlists across TIDAL, Apple Music, Beatport, Beatsource, and SoundCloud alongside local files, and protect your tags and crates with rolling portable `.cfbackup` snapshots and optional Google Drive / Dropbox sync.

---

## Download & Install (macOS 12+)

1. Download **`CrateForge-Installer.dmg`** (or **`CrateForge-macOS.zip`**) from the [**Releases**](https://github.com/stylisticdesigndev/CrateForge-App/releases) page.
2. Open the `.dmg` and drag **`CrateForge.app`** into **`/Applications`**.
3. On first launch, if macOS displays an unidentified-developer prompt (the app is ad-hoc signed), **Control-click** `CrateForge.app` → **Open** → **Open** (or allow it under **System Settings → Privacy & Security**).
4. Fresh standalone installs automatically store their clean SQLite library and settings in `~/Library/Application Support/CrateForge/db/`.

> **Note on Python / Audio Vetter:** Core library, routing, crate building, and streaming features work out of the box with macOS `python3` and bundled metadata support. For **Audio Vetter** speech scanning (`faster-whisper` / `demucs`), install the optional Python engine dependencies in `engine/requirements.txt`.

---

## Build from Source

```bash
# 1. Install frontend dependencies
cd app
npm install

# 2. Create the Python virtual environment and install engine dependencies
cd ..
python3 -m venv engine/venv
./engine/venv/bin/pip install -r engine/requirements.txt

# 3. Run headless tests
./engine/venv/bin/pytest -q

# 4. Build CrateForge.app, CrateForge-macOS.zip, and CrateForge-Installer.dmg
./app/build-macos-app.sh
```

Distributable outputs are written to `dist/CrateForge.app`, `dist/CrateForge-macOS.zip`, and `dist/CrateForge-Installer.dmg`.
