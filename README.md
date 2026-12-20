# Tresigallo Projection Mapping

Projection mapping, synchronized multi-projector playback, and real-time interactive spatial-audio visuals for the 8-wall Tresigallo installation (4 dual-wall projectors + Ambisonics via Plogue Bidule / IEM MultiEncoder).

## Repository Layout

```text
.
├── christmas_event/                # Real-time WebGL2 projection & interactive soundscape
│   ├── config.py                   # Room constants, projector UUIDs, sound objects, presets
│   ├── geometry.py                 # Pure-Python 3×3 homography solver & JSON save/reload
│   ├── osc_bridge.py               # Zero-dependency UDP OSC sender & listener
│   ├── ws_hub.py                   # Thread-safe 60 Hz state store & RFC 6455 WebSocket hub
│   ├── server.py                   # HTTP server, REST API, live calibration, kiosk launcher
│   ├── generate_christmas_stems.py # Offline NumPy synth for 6 seamless looping WAV stems
│   ├── start_christmas_event.command
│   ├── BIDULE_SETUP.md             # Plogue Bidule & IEM MultiEncoder wiring guide
│   ├── audio/                      # Generated 48 kHz 24-bit mono WAV stems (gitignored)
│   └── web/
│       ├── shared_projection.js    # WebGL2 fragment-shader mapper & WS client
│       ├── projector.html          # Fullscreen projector view (/projector/<1e2|3e4|5e6|7e8>)
│       ├── preview.html            # 2×2 live operator preview (/preview)
│       ├── controller.html         # Touch/Gamepad controller + Live Corner Calibration editor
│       └── controller.js
├── master_player.py                # Multi-mpv IPC playback engine + mobile Web UI + Bidule OSC
├── projection_mapper.py            # Offline 360° → 4-projector homography mapper (walls only)
├── projection_mapper_with_floor.py # Offline 360° → 4-projector mapper (walls + floor blend)
├── ambisonics_projection_overlay.py# Tkinter IEM MultiEncoder OSC → projector overlay bridge
├── mock_iem_sender.py              # Mock OSC trajectory sender for testing
├── a2b_clock_setter.py             # Studio A2B clock initialization helper
├── get_screens.swift               # AppKit NSScreen index helper
├── startup.command                 # macOS displayplacer + Bidule + master_player launcher
├── index.html                      # Project documentation page with embedded 3D model
├── calibration_merged.json         # Default merged walls-only calibration
├── calibration_floor.json          # Walls + floor calibration (Oct 4)
├── mapping_floor.json              # Walls + floor calibration (Sep 27)
└── mapping.json                    # Walls-only calibration (legacy + *_new.png keys)
```

## Real-Time Interactive System (`christmas_event/`)

Runs with **zero external runtime dependencies** (Python 3 stdlib only).

### 1. Generate the 6 Christmas WAV stems (optional, one-time)

```bash
uv run --with numpy python3 christmas_event/generate_christmas_stems.py
```

Writes 6 seamless looping 48 kHz 24-bit mono PCM stems into `christmas_event/audio/`.

### 2. Start the server

```bash
# Local 2×2 preview + controller
python3 christmas_event/server.py --mode preview

# Choose a specific calibration JSON (and key family for mapping.json)
python3 christmas_event/server.py --mode preview --calibration calibration_floor.json
python3 christmas_event/server.py --mode preview --calibration mapping.json --key-variant legacy

# Launch 4 fullscreen Chrome kiosk windows on the Tresigallo Mac Studio
python3 christmas_event/server.py --mode projectors
```

On the Mac Studio you can also double-click `christmas_event/start_christmas_event.command`.

### 3. Interfaces & Controls

- **`/controller`**: Touch/mouse 360° octagonal room radar, Gamepad/Joystick support (`L-Stick` aim, `A/Cross` pick/release, `X` cycle, `Y` mute, `R-Stick` gain, `Start` auto-orbit), keyboard fallback (`Arrows`/`Space`/`Tab`), Web Audio API **HRTF 3D audio preview**, scene presets, OSC target settings, and the **Live Corner Calibration** editor (drag corners or nudge by pixel, toggle wireframe across all projectors, and save to a new `.json` file).
- **`/preview`**: Live 2×2 calibrated WebGL2 preview of all 4 projectors (`1e2`, `3e4`, `5e6`, `7e8`).
- **`/projector/<id>`**: Borderless fullscreen output for each physical projector (`H` wireframe, `F` fullscreen).

See [christmas_event/BIDULE_SETUP.md](christmas_event/BIDULE_SETUP.md) for wiring the 6 WAV stems into IEM MultiEncoder (OSC UDP port `9002`).

## Pre-Rendered 360° Video & Ambisonics Pipeline

- **Mapping**: `projection_mapper.py` (walls only) and `projection_mapper_with_floor.py` (walls + floor blending) convert 360° equirectangular videos into four `1920×1080` projector MP4 streams.
- **Playback**: `master_player.py` launches 4 synchronized borderless `mpv` instances via Unix IPC sockets, restores screen ordering via `displayplacer` UUIDs, triggers Plogue Bidule audio via OSC (`127.0.0.1:8000`), and serves a mobile-friendly playlist Web UI on port `8080`.
- **Startup**: `startup.command` applies the hardcoded `displayplacer` layout, initializes the A2B clock, opens the Bidule layout, and starts `master_player.py`.

Media files (`*.mp4`, `*.mov`, `*.wav`, `*.png`, `*.blend`) and virtual environments are excluded via `.gitignore`.
