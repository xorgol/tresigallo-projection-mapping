# Plogue Bidule & IEM MultiEncoder Setup Guide

This guide explains how to connect the 6 looping Christmas sound objects from `christmas_event/audio/` into **IEM MultiEncoder** inside Plogue Bidule so moving an object in the room (via Gamepad or Tablet) moves both its 3D sound position and its real-time visual representation on the 4 Tresigallo projectors.

## 1. Audio Stems (Channels 1–6)

Create 6 mono **Audio File Player** modules in Bidule, enable **Loop**, and load:

| Channel | Sound Object | WAV Stem (`christmas_event/audio/`) | Loop Length |
|---|---|---|---|
| `1` | Sleigh Bells | `01_sleigh_bells.wav` | `24.0s` |
| `2` | Crackling Fireplace | `02_fireplace.wav` | `28.0s` |
| `3` | Church Carillon | `03_church_carillon.wav` | `32.0s` |
| `4` | Music Box | `04_music_box.wav` | `24.0s` |
| `5` | Winter Wind | `05_winter_wind.wav` | `28.0s` |
| `6` | Angelic Choir Pad | `06_choir_pad.wav` | `32.0s` |

All 6 files are **48 kHz, 24-bit mono PCM** with equal-power overlap-add tail wrapping for click-free looping.

## 2. Routing into IEM MultiEncoder (3rd-Order Ambisonics)

1. Insert the **IEM MultiEncoder** VST3/AU plugin (set to **6 input channels**, **3rd Order**, **AmbiX / SN3D / ACN**).
2. Wire the mono output of each Audio File Player (`1..6`) to inputs `1..6` of **IEM MultiEncoder**.
3. Wire the 16-channel 3rd-Order AmbiX output of **IEM MultiEncoder** directly into your existing Ambisonic decoder chain in `ambix_wSub_receiver.bidule`.
4. Start all 6 Audio File Players looping simultaneously.

## 3. Enabling Real-Time OSC Control

1. Open the **IEM MultiEncoder** plugin UI and click **OSC** in the top bar.
2. Enable **OSC Receiver** on UDP port **`9002`** (the default `--osc-port` of `christmas_event/server.py`).
3. Confirm the address format in `/controller` under **Room Alignment & Plogue Bidule OSC**:
   - **IEM Flat** (default for modern IEM MultiEncoder): `/MultiEncoder/azimuth0`, `/MultiEncoder/elevation0`, `/MultiEncoder/gain0`, `/MultiEncoder/mute0` (zero-indexed `0..5`).
   - **Slash Indexed** (alternative / custom Bidule OSC mapping): `/MultiEncoder/1/azimuth`, `/MultiEncoder/1/elevation`, `/MultiEncoder/1/gain`, `/MultiEncoder/1/mute` (one-indexed `1..6`).
   - Select **Both** if you are unsure which format your version expects.

## 4. Aligning Room Front (`0°`) in Tresigallo

- On the `/controller` page, adjust **Room Yaw Offset** until dragging Channel 1 (`Sleigh Bells`) to **`FRONT 0°`** places its visual directly on the wall your audience considers the front of the room, and test moving it Left (`+90°`) vs Right (`-90°`) with **Azimuth Direction** (`Standard IEM` vs `Inverted`).
- On any projector window (`/projector/<id>`), press **`H`** to toggle calibration wireframe corners or **`F`** to toggle fullscreen.
