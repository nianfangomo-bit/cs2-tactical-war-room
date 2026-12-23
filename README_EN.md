# CS2 Tactical War Room

**English** | [简体中文](README.md)

> **Local-first, zero-AI-hallucination** Counter-Strike 2 tactical review & pre-match scouting workbench.
> Built for 5-stacks, IGLs, and coaches: **60 FPS 2D Radar Replay**, **Economy-Split Route Overlays**, **Official CS2 Two-Way Sync**, **De-Overfitted Math Scouting & 1-Click Key-Round Jump**, **5-POV Pistol Round Exporter**, and an **In-Game Hands-Free Utility Trainer**.

🎥 **Watch 43-second Demo on YouTube**: https://youtu.be/7F8omboyu-U

![Live 2D Tactical Radar Preview](docs/screenshots/demo_preview.gif)

---

## Interface Preview

### 1. 2D Tactical Radar Replay & Duel Timeline
![2D Tactical Radar Replay](docs/screenshots/01_radar_replay.png)

### 2. Economy-Split Route Overlay & Synced Multi-Round Playback
![Economy Route Overlay](docs/screenshots/02_route_overlay.png)

### 3. Pre-Match Opponent Scouting (De-Overfitted Stats + Key Rounds Jump to 2D)
![Opponent Scouting Dashboard](docs/screenshots/03_scouting_dashboard.png)

### 4. 5-POV Pistol & Default Tactic Video Library (Per-Demo / Per-Tactic Folders)
![1P Tactic Video Library](docs/screenshots/04_tactic_library.png)

---

## Core Features

- **🗺️ 2D Tactical Radar & Multi-Round Comparison**
  - Fast local `.dem` parsing via `demoparser2` (works with **FACEIT, Valve MM, Perfect World, and 5E** demos).
  - 60 FPS smooth replay with 10-player positions, HP rings, true aim cones, smoke/molotov/HE/flash trajectories & detonations, C4 plants, and duel timelines.
  - Auto-classifies **Pistol / Eco / Force / Full Buy** rounds by team equipment value (`current_equip_value`), with multi-match route overlays, multi-round small-multiples grid, **`▶ Sync Play`**, Focus Canvas (`F` key), and pure Mini-Map HUD (`?hud=1` for OBS).
- **🎯 De-Overfitted Pre-Match Scouting (Pure Geometry & Stats, 0 AI)**
  - **Zero-Config Auto-Watch**: Monitors local demo folders (Steam `replays`, Perfect World, 5E, or custom directories) and automatically parses new demos in the background. Also supports **FACEIT Data API v4** and batch `.dem/.gz/.bz2/.zip` URL downloads.
  - **Recent Matches Key-Rounds Index → 1-Click Jump to 2D**: Surfaces the highest-value rounds from the opponent's last 1–3 matches (R1/R13 pistol rounds, opening gun rounds, early CT pushes). Click any row to jump straight into that exact round on the 2D radar.
  - **Honest Base Stats & Position-Agnostic Math Habits**: Raw `x/n` site counts, Gun-Round First-Kill Timing histogram (`<15s / 15–25s / 25–40s / >40s`, median, first-kill rate & win-after-FK rate), and **Shannon-entropy consistency scoring** to distinguish fixed-habit anchors from dynamic spawn-fillers—without hardcoding map positions.
  - **1-Click Shareable Briefing Cards**: Renders crisp `1440×920` T & CT PNG cards locally to drop into Discord/team chat.
- **🎬 5-POV Pistol & Default Tactic Video Library**
  - Click **Record 5-POV** directly from the 2D radar toolbar to export clean, individual `01–05` first-person `.mp4` clips organized under `exports/tactic_packs/<demo>/<tactic>/` so you can send each teammate their exact role clip to study at `0.25x / 0.5x / 1x`.
- **🏋️ In-Game Hands-Free Utility Trainer**
  - Bookmark lineups from any replay or scouting report and launch an `-insecure` local practice server with two-stage training (Guided Aim Lock → Blind-Aim `getpos` live accuracy check) controlled entirely inside CS2 via hotkeys (`F6` reset / `F7` guided-blind toggle / `F8` next / `F9` prev / `F10` mark rep / `N` rethrow).
- **🔗 Optional CS2 Client Sync (Official Interfaces, 0 VAC Risk)**
  - Switch between `2D Only`, `Control CS2`, `Follow CS2`, and `Two-Way` using Valve's official `-netconport` and Game State Integration (GSI)—zero memory reading, zero injection.
- **🌐 Bilingual & Dual-Theme Desktop UI**
  - Matte dark desktop shell with a left icon rail, 1-click **Dark / Light** theme toggle, and 1-click **`EN / 中文`** language toggle in the top bar (or open `http://127.0.0.1:18765/?lang=en`).

---

## Quick Start (3 Steps)

### 1. Prerequisites
- **Python 3.10+** (https://www.python.org/downloads/ — check **`Add Python to PATH`** on Windows).
- FFmpeg is **bundled automatically** via `imageio-ffmpeg` in `requirements.txt` (no manual PATH setup required!).

### 2. Clone & Launch
```powershell
git clone https://github.com/nianfangomo-bit/cs2-tactical-war-room.git
cd cs2-tactical-war-room
```

- **Windows (1-Click)**: Double-click **`start_warroom.bat`** (auto-checks Python, installs `requirements.txt` on first run, and opens `http://127.0.0.1:18765`).
- **Command Line (Windows / macOS / Linux)**:
  ```bash
  pip install -r requirements.txt
  python server/app.py
  ```
  Then open `http://127.0.0.1:18765/?lang=en` in your browser.

### 3. Optional CS2 Client Sync Setup
To enable `Control CS2`, `Two-Way Sync`, or the `In-Game Utility Trainer`:
1. In Steam, right-click **Counter-Strike 2 → Properties → Launch Options** and add:
   ```text
   -netconport 2121
   ```
2. Click the top-right sync pill (`● 2D Only ▾`) → **CS2 Connection Setup** → **Install CS2 GSI cfg**.

---

## FAQ

- **Is this VAC safe?**
  - Yes. It only reads local `.dem` files and communicates with CS2 exclusively via Valve's official `-netconport` console port and official GSI JSON webhook. Zero process injection or memory reading. Practice mode runs locally with `-insecure`.
- **Do I need to install FFmpeg manually?**
  - No! `requirements.txt` includes `imageio-ffmpeg`, so MP4 recording works out of the box. If you already have a system `ffmpeg` on `PATH`, the workbench uses it automatically.

---

## Local Data & Privacy

`uploads/`, `cache/`, `exports/`, `data/`, `cfg_profiles/`, `*.dem`, and `*.mp4` are all gitignored by default so your personal demos, API keys, and CFG backups stay strictly on your local drive.

## License

Released under the [MIT License](LICENSE).
