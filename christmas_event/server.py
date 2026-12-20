"""HTTP server, API endpoints, and macOS kiosk launcher for the Christmas event."""

import argparse
from enum import Enum
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse
import webbrowser

from audio_manager import (
    AudioAssetRegistry,
    build_stem_pack_data,
    discover_audio_library,
    prepare_mono_stem_wav,
    prepare_soundbed_audio,
)
from bidule_builder import (
    AllraLayoutInfo,
    discover_allra_layouts,
    generate_bidule_file,
    generate_soundscape_bidule_file,
    launch_bidule_file,
)
from config import (
    AUDIO_ROOT,
    AudioAssetRole,
    AudioDevicePreset,
    BASE_DIR,
    BIDULE_GENERATED_DIR,
    CALIBRATION_FILE_PATH,
    CUSTOM_ICONS_DIR,
    DEFAULT_ALLRA_LAYOUT_PATH,
    DEFAULT_HTTP_PORT,
    DEFAULT_OSC_IN_PORT,
    DEFAULT_OSC_OUT_PORT,
    DEFAULT_OSC_TARGET_IP,
    DEFAULT_WS_PORT,
    LaunchMode,
    LoopMode,
    MAX_ICON_UPLOAD_BYTES,
    PROJECTOR_CONFIGS,
    PROJECTOR_HEIGHT,
    PROJECTOR_WIDTH,
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_ICON_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    VIDEO_CACHE_DIR,
    WEB_ROOT,
    WORKSPACE_ROOT,
)
from geometry import (
    KeyVariant,
    load_projector_calibrations,
    save_calibration_json,
    update_projector_corners,
)
from osc_bridge import OscReceiver, OscSender
from video_pipeline import discover_local_videos, prepare_video_asset
from ws_hub import EventStateStore, WebSocketHub


CONTENT_TYPES: Dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".aif": "audio/aiff",
    ".aiff": "audio/aiff",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
}

CHROME_BINARY_PATH = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DISPLAYPLACER_PATH = "/opt/homebrew/bin/displayplacer"
MAX_JSON_BODY_BYTES = 1024 * 1024
STREAM_CHUNK_BYTES = 256 * 1024
UPLOAD_CHUNK_BYTES = 1024 * 1024


def get_local_ip() -> str:
    """Discover the host LAN IP so phones/tablets can connect to /controller."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def detect_projector_origins() -> Dict[str, Tuple[int, int]]:
    """Query displayplacer for persistent UUID origins, falling back to layout defaults."""
    origins: Dict[str, Tuple[int, int]] = {
        spec.projector_id.value: (spec.fallback_origin_x, spec.fallback_origin_y)
        for spec in PROJECTOR_CONFIGS
    }

    if not os.path.exists(DISPLAYPLACER_PATH):
        return origins

    try:
        output = subprocess.check_output([DISPLAYPLACER_PATH, "list"], text=True)
    except (subprocess.SubprocessError, OSError):
        return origins

    blocks = output.split("Persistent screen id:")[1:]
    uuid_to_origin: Dict[str, Tuple[int, int]] = {}
    for block in blocks:
        uuid = block.split("\n", 1)[0].strip()
        match = re.search(r"Origin:\s*\((-?\d+),\s*(-?\d+)\)", block)
        if match:
            uuid_to_origin[uuid] = (int(match.group(1)), int(match.group(2)))

    for spec in PROJECTOR_CONFIGS:
        if spec.display_uuid in uuid_to_origin:
            origins[spec.projector_id.value] = uuid_to_origin[spec.display_uuid]

    return origins


def discover_calibration_files() -> List[Dict[str, str]]:
    """List valid projector calibration JSONs (excluding AllRA speaker layouts)."""
    results: List[Dict[str, str]] = []
    seen = set()
    for folder_label, folder_path in (("christmas_event", BASE_DIR), ("workspace", WORKSPACE_ROOT)):
        if not folder_path.exists() or not folder_path.is_dir():
            continue
        for candidate in sorted(folder_path.glob("*.json"), key=lambda p: p.name.lower()):
            if candidate.name.startswith("._") or candidate.name in seen:
                continue
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not isinstance(raw, dict):
                continue
            is_cal = any(isinstance(v, dict) and "left_wall" in v for v in raw.values())
            if not is_cal:
                continue
            seen.add(candidate.name)
            results.append({
                "filename": candidate.name,
                "folder": folder_label,
                "path": str(candidate.resolve()),
            })
    return results


def _resolve_allra_layout(layout_name: str) -> AllraLayoutInfo:
    """Resolve an AllRADecoder layout JSON by filename from known folders."""
    layouts = discover_allra_layouts([WORKSPACE_ROOT.parent])
    if not layouts:
        raise FileNotFoundError(
            f"No AllRADecoder layout JSONs found (expected {DEFAULT_ALLRA_LAYOUT_PATH.name})."
        )
    target = Path(layout_name).name.strip() if layout_name else DEFAULT_ALLRA_LAYOUT_PATH.name
    for info in layouts:
        if info.filename == target:
            return info
    return layouts[0]


def _parse_audio_device_preset(raw_value: object) -> AudioDevicePreset:
    """Parse an audio device preset string into AudioDevicePreset enum."""
    raw = str(raw_value or AudioDevicePreset.MADIFACE_XT.value).strip()
    for member in AudioDevicePreset:
        if member.value == raw:
            return member
    return AudioDevicePreset.MADIFACE_XT


def _build_and_maybe_launch_bidule(
    wav_path: Path,
    audio_channels: int,
    video_id: str,
    layout_name: str,
    device_preset: AudioDevicePreset,
    custom_device: str,
    channel_offset: int,
    decoder_order: int,
    loop_mode: LoopMode,
    launch_after: bool,
) -> Tuple[Path, bool, str, AllraLayoutInfo]:
    """Generate a .bidule patch for wav_path + layout and optionally open Plogue Bidule."""
    layout = _resolve_allra_layout(layout_name)
    safe_vid = re.sub(r"[^A-Za-z0-9._-]+", "_", video_id).strip("_")[:48] or "video"
    safe_layout = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(layout.filename).stem).strip("_")[:40]
    out_path = BIDULE_GENERATED_DIR / f"{safe_vid}_{safe_layout}.bidule"

    generate_bidule_file(
        wav_path=wav_path,
        ambisonic_channels=audio_channels,
        layout=layout,
        output_path=out_path,
        device_preset=device_preset,
        custom_device_name=custom_device,
        channel_offset=channel_offset,
        decoder_order=decoder_order if decoder_order > 0 else None,
        loop_mode=loop_mode,
    )

    if not launch_after:
        return out_path, False, f"Generated {out_path.name}.", layout

    launched, msg = launch_bidule_file(out_path)
    return out_path, launched, msg, layout


class BodyDelivery(Enum):
    """Controls whether HTTP responses include the payload body or headers only."""

    WITH_BODY = "with_body"
    HEADERS_ONLY = "headers_only"


class ChristmasEventHandler(BaseHTTPRequestHandler):
    """HTTP handler serving projector views, controller UI, REST API, and WAV stems."""

    calibration_lock = threading.Lock()
    calibration_data: Dict = {}
    calibration_payload: bytes = b"{}"
    state_store: EventStateStore
    ws_hub: WebSocketHub
    audio_registry: AudioAssetRegistry = AudioAssetRegistry()
    valid_projector_ids = {spec.projector_id.value for spec in PROJECTOR_CONFIGS}

    def log_message(self, format: str, *args: object) -> None:
        """Suppress noisy per-request console logs during 60 Hz operation."""
        return

    def _send_bytes(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str,
        delivery: BodyDelivery = BodyDelivery.WITH_BODY,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if delivery == BodyDelivery.WITH_BODY:
            self.wfile.write(body)

    def _stream_file_bytes(self, file_path: Path, start: int, length: int) -> None:
        """Stream a byte slice in fixed-size chunks to support multi-GB video files."""
        remaining = length
        try:
            with file_path.open("rb") as fh:
                fh.seek(start)
                while remaining > 0:
                    chunk = fh.read(min(STREAM_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _send_file(
        self,
        file_path: Path,
        delivery: BodyDelivery = BodyDelivery.WITH_BODY,
    ) -> None:
        if not file_path.exists() or not file_path.is_file():
            self._send_bytes(HTTPStatus.NOT_FOUND, b"Not Found", "text/plain", delivery)
            return

        ext = file_path.suffix.lower()
        content_type = CONTENT_TYPES.get(ext, "application/octet-stream")
        file_size = file_path.stat().st_size

        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            self._send_file_range(
                file_path, file_size, content_type, range_header, delivery
            )
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(file_size))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        if delivery == BodyDelivery.WITH_BODY:
            self._stream_file_bytes(file_path, 0, file_size)

    def _send_file_range(
        self,
        file_path: Path,
        file_size: int,
        content_type: str,
        range_header: str,
        delivery: BodyDelivery = BodyDelivery.WITH_BODY,
    ) -> None:
        """Handle HTTP 206 Partial Content requests required by Safari/Chrome media players."""
        spec = range_header.replace("bytes=", "", 1).split(",")[0].strip()
        start_str, _, end_str = spec.partition("-")
        start = int(start_str) if start_str else 0
        end = int(end_str) if end_str else file_size - 1
        end = min(end, file_size - 1)

        if start < 0 or start > end or start >= file_size:
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{file_size}")
            self.end_headers()
            return

        length = end - start + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Content-Length", str(length))
        self.end_headers()

        if delivery == BodyDelivery.WITH_BODY:
            self._stream_file_bytes(file_path, start, length)

    def _handle_read(self, delivery: BodyDelivery) -> None:
        """Serve GET and HEAD requests uniformly."""
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/":
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/controller")
            self.end_headers()
            return

        if path == "/controller":
            self._send_file(WEB_ROOT / "controller.html", delivery)
            return

        if path == "/preview":
            self._send_file(WEB_ROOT / "preview.html", delivery)
            return

        if path.startswith("/projector/"):
            proj_id = path.split("/projector/", 1)[1].strip("/")
            if proj_id not in self.valid_projector_ids:
                self._send_bytes(
                    HTTPStatus.NOT_FOUND, b"Unknown projector", "text/plain", delivery
                )
                return
            self._send_file(WEB_ROOT / "projector.html", delivery)
            return

        if path == "/api/calibration":
            with self.calibration_lock:
                payload = self.calibration_payload
            self._send_bytes(
                HTTPStatus.OK,
                payload,
                CONTENT_TYPES[".json"],
                delivery,
            )
            return

        if path == "/api/state":
            payload = json.dumps(self.state_store.get_snapshot()).encode("utf-8")
            self._send_bytes(HTTPStatus.OK, payload, CONTENT_TYPES[".json"], delivery)
            return

        if path == "/api/video/library":
            layouts = discover_allra_layouts([WORKSPACE_ROOT.parent])
            body = {
                "videos": discover_local_videos(WORKSPACE_ROOT, VIDEO_CACHE_DIR),
                "layouts": [info.to_summary_dict() for info in layouts],
                "calibrations": discover_calibration_files(),
            }
            payload = json.dumps(body).encode("utf-8")
            self._send_bytes(HTTPStatus.OK, payload, CONTENT_TYPES[".json"], delivery)
            return

        if path == "/api/audio/library":
            body = discover_audio_library(self.audio_registry)
            payload = json.dumps(body).encode("utf-8")
            self._send_bytes(HTTPStatus.OK, payload, CONTENT_TYPES[".json"], delivery)
            return

        if path.startswith("/audio_asset/"):
            asset_id = path.replace("/audio_asset/", "", 1).strip("/")
            resolved = self.audio_registry.resolve(asset_id)
            if resolved is None:
                self._send_bytes(HTTPStatus.NOT_FOUND, b"Audio asset not found", "text/plain", delivery)
                return
            self._send_file(resolved, delivery)
            return

        if path.startswith("/custom_icons/"):
            rel_name = Path(path.replace("/custom_icons/", "", 1)).name
            self._send_file(CUSTOM_ICONS_DIR / rel_name, delivery)
            return

        if path.startswith("/audio/"):
            rel_name = Path(path.replace("/audio/", "", 1)).name
            self._send_file(AUDIO_ROOT / rel_name, delivery)
            return

        if path.startswith("/video_cache/"):
            rel_name = Path(path.replace("/video_cache/", "", 1)).name
            self._send_file(VIDEO_CACHE_DIR / rel_name, delivery)
            return

        safe_rel = path.lstrip("/")
        target = (WEB_ROOT / safe_rel).resolve()
        if str(target).startswith(str(WEB_ROOT.resolve())) and target.is_file():
            self._send_file(target, delivery)
            return

        self._send_bytes(HTTPStatus.NOT_FOUND, b"Not Found", "text/plain", delivery)

    def do_HEAD(self) -> None:
        """Handle HEAD requests for audio streams and static pages."""
        self._handle_read(BodyDelivery.HEADERS_ONLY)

    def do_GET(self) -> None:
        """Route static UI views, REST GET endpoints, and audio assets."""
        self._handle_read(BodyDelivery.WITH_BODY)

    def _read_json_body(self) -> Optional[Dict]:
        """Parse and validate an incoming JSON POST body."""
        content_len = int(self.headers.get("Content-Length", "0"))
        if content_len <= 0 or content_len > MAX_JSON_BODY_BYTES:
            return None

        raw_body = self.rfile.read(content_len)
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _handle_calibration_update(self, cmd: Dict) -> None:
        """Apply live corner edits, recompute homographies, and broadcast via WS."""
        proj_id = str(cmd.get("projector_id", ""))
        left_wall = cmd.get("left_wall")
        right_wall = cmd.get("right_wall")
        center_floor = cmd.get("center_floor")

        if proj_id not in self.valid_projector_ids:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": f"Unknown projector: {proj_id}"}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        if not isinstance(left_wall, list) or not isinstance(right_wall, list):
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "left_wall and right_wall lists required."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        try:
            with self.calibration_lock:
                updated = update_projector_corners(
                    self.calibration_data,
                    proj_id,
                    left_wall,
                    right_wall,
                    center_floor,
                )
                self.calibration_data = updated
                self.calibration_payload = json.dumps(updated).encode("utf-8")
                snapshot = json.loads(self.calibration_payload.decode("utf-8"))
        except (ValueError, KeyError, TypeError) as err:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": str(err)}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        self.ws_hub.broadcast_json({"type": "calibration", "calibration": snapshot})
        self._send_bytes(
            HTTPStatus.OK,
            json.dumps({"ok": True, "calibration": snapshot}).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_calibration_save(self, cmd: Dict) -> None:
        """Save the current live calibration corners to a new JSON in the workspace root."""
        raw_name = str(cmd.get("filename", "calibration_tuned.json")).strip()
        safe_name = Path(raw_name).name
        if not safe_name:
            safe_name = "calibration_tuned.json"
        if not safe_name.lower().endswith(".json"):
            safe_name += ".json"

        # Restrict writes strictly to the christmas_event directory.
        clean_name = re.sub(r"[^A-Za-z0-9._-]", "_", safe_name)
        out_path = BASE_DIR / clean_name

        with self.calibration_lock:
            save_calibration_json(self.calibration_data, out_path)

        self._send_bytes(
            HTTPStatus.OK,
            json.dumps({
                "ok": True,
                "filename": clean_name,
                "path": str(out_path),
            }).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_video_upload(self) -> None:
        """Stream an uploaded 360 video file directly into video_cache/uploads."""
        raw_name = self.headers.get("X-Filename", "").strip()
        if not raw_name:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Missing X-Filename header."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(raw_name).name).strip("_")
        ext = Path(safe_name).suffix.lower()
        if ext not in SUPPORTED_VIDEO_EXTENSIONS:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": f"Unsupported video format: {ext}"}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        content_len = int(self.headers.get("Content-Length", "0"))
        if content_len <= 0:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Empty upload body."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        uploads_dir = VIDEO_CACHE_DIR / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dest_path = uploads_dir / safe_name

        remaining = content_len
        written = 0
        try:
            with dest_path.open("wb") as fh:
                while remaining > 0:
                    chunk = self.rfile.read(min(UPLOAD_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    fh.write(chunk)
                    remaining -= len(chunk)
                    written += len(chunk)
        except OSError as err:
            self._send_bytes(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                json.dumps({"ok": False, "error": f"Upload write failed: {err}"}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        self._send_bytes(
            HTTPStatus.OK,
            json.dumps({
                "ok": True,
                "filename": safe_name,
                "path": str(dest_path.resolve()),
                "bytes": written,
            }).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _run_video_load_worker(
        self,
        source_path: Path,
        layout_name: str,
        device_preset: AudioDevicePreset,
        custom_device: str,
        channel_offset: int,
        decoder_order: int,
        auto_launch_bidule: bool,
    ) -> None:
        """Background task: extract Ambisonics WAV, prep MP4, generate & launch .bidule."""
        try:
            asset = prepare_video_asset(
                source_path,
                cache_dir=VIDEO_CACHE_DIR,
                on_status=self.state_store.set_video_status_message,
            )

            bidule_path: Optional[Path] = None
            launched = False
            status_msg = f"Ready: {asset.title}"
            if asset.wav_path is not None and asset.audio_channels > 0:
                self.state_store.set_video_status_message(
                    f"Generating Bidule patch with {layout_name}..."
                )
                video_snapshot = self.state_store.get_video_state_copy()
                loop_mode = (
                    LoopMode.LOOP if video_snapshot.get("loop") else LoopMode.ONCE
                )
                bidule_path, launched, bidule_msg, layout = _build_and_maybe_launch_bidule(
                    wav_path=asset.wav_path,
                    audio_channels=asset.audio_channels,
                    video_id=asset.video_id,
                    layout_name=layout_name,
                    device_preset=device_preset,
                    custom_device=custom_device,
                    channel_offset=channel_offset,
                    decoder_order=decoder_order,
                    loop_mode=loop_mode,
                    launch_after=auto_launch_bidule,
                )
                status_msg = f"Ready: {asset.title} | {layout.filename} | {bidule_msg}"

            self.state_store.set_video_ready(asset, bidule_path, launched, status_msg)
        except Exception as err:
            self.state_store.set_video_error(f"Video load failed: {err}")

    def _handle_video_load(self, cmd: Dict) -> None:
        """Start background probing, extraction, MP4 prep, and Bidule generation."""
        raw_path = str(cmd.get("path", "")).strip()
        if not raw_path:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Missing video path."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        source_path = Path(raw_path).expanduser().resolve()
        if not source_path.exists() or not source_path.is_file():
            self._send_bytes(
                HTTPStatus.NOT_FOUND,
                json.dumps({"ok": False, "error": f"Video file not found: {source_path}"}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        layout_name = str(cmd.get("allra_layout_file", DEFAULT_ALLRA_LAYOUT_PATH.name)).strip()
        device_preset = _parse_audio_device_preset(cmd.get("audio_device_preset"))
        custom_device = str(cmd.get("audio_device_custom", "")).strip()
        channel_offset = max(0, int(cmd.get("audio_channel_offset", 0) or 0))
        decoder_order = max(0, int(cmd.get("decoder_order", 0) or 0))
        auto_launch = bool(cmd.get("auto_launch_bidule", True))

        self.state_store.apply_command({
            "action": "video_settings",
            "allra_layout_file": layout_name,
            "audio_device_preset": device_preset.value,
            "audio_device_custom": custom_device,
            "audio_channel_offset": channel_offset,
            "decoder_order": decoder_order,
        })
        self.state_store.set_video_preparing(
            source_path.name,
            str(source_path),
            f"Preparing {source_path.name}...",
        )

        worker = threading.Thread(
            target=self._run_video_load_worker,
            args=(
                source_path,
                layout_name,
                device_preset,
                custom_device,
                channel_offset,
                decoder_order,
                auto_launch,
            ),
            daemon=True,
        )
        worker.start()

        self._send_bytes(
            HTTPStatus.ACCEPTED,
            json.dumps({"ok": True, "status": "preparing"}).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_launch_bidule(self, cmd: Dict) -> None:
        """Regenerate and optionally launch the .bidule file for the loaded 360 video."""
        vstate = self.state_store.get_video_state_copy()
        wav_raw = str(vstate.get("wav_path", "")).strip()
        if not wav_raw or not Path(wav_raw).exists():
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "No extracted Ambisonics WAV is currently loaded."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        layout_name = str(cmd.get("allra_layout_file", vstate.get("allra_layout_file", ""))).strip()
        device_preset = _parse_audio_device_preset(
            cmd.get("audio_device_preset", vstate.get("audio_device_preset"))
        )
        custom_device = str(
            cmd.get("audio_device_custom", vstate.get("audio_device_custom", ""))
        ).strip()
        channel_offset = max(0, int(cmd.get("audio_channel_offset", vstate.get("audio_channel_offset", 0)) or 0))
        decoder_order = max(0, int(cmd.get("decoder_order", vstate.get("decoder_order", 0)) or 0))
        launch_after = bool(cmd.get("launch", True))
        loop_mode = LoopMode.LOOP if vstate.get("loop") else LoopMode.ONCE

        try:
            out_path, launched, msg, layout = _build_and_maybe_launch_bidule(
                wav_path=Path(wav_raw),
                audio_channels=int(vstate.get("audio_channels", 0) or 1),
                video_id=str(vstate.get("video_id", "video")),
                layout_name=layout_name,
                device_preset=device_preset,
                custom_device=custom_device,
                channel_offset=channel_offset,
                decoder_order=decoder_order,
                loop_mode=loop_mode,
                launch_after=launch_after,
            )
        except Exception as err:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": str(err)}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        self.state_store.set_video_bidule_info(
            bidule_path=out_path,
            launched=launched,
            layout_name=layout.filename,
            device_preset=device_preset,
            custom_device=custom_device,
            channel_offset=channel_offset,
            decoder_order=decoder_order,
            status_message=msg,
        )
        self._send_bytes(
            HTTPStatus.OK,
            json.dumps({
                "ok": True,
                "bidule_path": str(out_path),
                "bidule_name": out_path.name,
                "launched": launched,
                "layout": layout.filename,
                "message": msg,
            }).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_calibration_load(self, cmd: Dict) -> None:
        """Load a selected calibration JSON from christmas_event or workspace and broadcast."""
        raw_name = Path(str(cmd.get("filename", "")).strip()).name
        if not raw_name:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Missing calibration filename."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        candidate: Optional[Path] = None
        for folder in (BASE_DIR, WORKSPACE_ROOT):
            path = folder / raw_name
            if path.exists() and path.is_file():
                candidate = path
                break

        if candidate is None:
            self._send_bytes(
                HTTPStatus.NOT_FOUND,
                json.dumps({"ok": False, "error": f"Calibration file not found: {raw_name}"}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        raw_variant = str(cmd.get("key_variant", KeyVariant.AUTO.value))
        variant = next((v for v in KeyVariant if v.value == raw_variant), KeyVariant.AUTO)

        try:
            loaded = load_projector_calibrations(candidate, variant=variant)
            with self.calibration_lock:
                self.calibration_data = loaded
                self.calibration_payload = json.dumps(loaded).encode("utf-8")
                snapshot = json.loads(self.calibration_payload.decode("utf-8"))
        except Exception as err:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": str(err)}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        self.ws_hub.broadcast_json({"type": "calibration", "calibration": snapshot})
        self._send_bytes(
            HTTPStatus.OK,
            json.dumps({"ok": True, "calibration": snapshot}).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_audio_upload(self) -> None:
        """Stream an uploaded audio file, normalize/preview it, and optionally assign it."""
        raw_name = self.headers.get("X-Filename", "").strip()
        role_raw = self.headers.get("X-Audio-Role", AudioAssetRole.MONO_STEM.value).strip().lower()
        target_id = self.headers.get("X-Target-Id", "").strip()

        if not raw_name:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Missing X-Filename header."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(raw_name).name).strip("_")
        ext = Path(safe_name).suffix.lower()
        if ext not in SUPPORTED_AUDIO_EXTENSIONS:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": f"Unsupported audio format: {ext}"}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        content_len = int(self.headers.get("Content-Length", "0"))
        if content_len <= 0:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Empty audio upload body."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        uploads_dir = AUDIO_ROOT / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        temp_path = uploads_dir / safe_name

        remaining = content_len
        try:
            with temp_path.open("wb") as fh:
                while remaining > 0:
                    chunk = self.rfile.read(min(UPLOAD_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    fh.write(chunk)
                    remaining -= len(chunk)

            if role_raw == AudioAssetRole.SOUNDBED.value:
                bidule_path, preview_url, channels, ambi_order, dur = prepare_soundbed_audio(
                    temp_path, self.audio_registry
                )
                if target_id:
                    self.state_store.assign_soundbed_audio(
                        target_id, bidule_path.name, str(bidule_path), preview_url,
                        channels, ambi_order, dur,
                    )
                self._send_bytes(
                    HTTPStatus.OK,
                    json.dumps({
                        "ok": True,
                        "role": AudioAssetRole.SOUNDBED.value,
                        "filename": bidule_path.name,
                        "path": str(bidule_path),
                        "preview_url": preview_url,
                        "channels": channels,
                        "ambisonic_order": ambi_order,
                        "duration_sec": round(dur, 2),
                    }).encode("utf-8"),
                    CONTENT_TYPES[".json"],
                )
                return

            final_path, info = prepare_mono_stem_wav(temp_path, self.audio_registry)
            if target_id:
                self.state_store.assign_object_audio(
                    target_id, final_path.name, str(final_path), info.preview_url
                )
            self._send_bytes(
                HTTPStatus.OK,
                json.dumps({"ok": True, "role": AudioAssetRole.MONO_STEM.value, "asset": info.to_dict()}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
        except Exception as err:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": f"Audio processing failed: {err}"}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )

    def _handle_icon_upload(self) -> None:
        """Save an uploaded custom icon image (PNG/SVG/JPG/WebP) and optionally assign it."""
        raw_name = self.headers.get("X-Filename", "").strip()
        object_id = self.headers.get("X-Object-Id", "").strip()
        if not raw_name:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Missing X-Filename header."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(raw_name).name).strip("_")
        ext = Path(safe_name).suffix.lower()
        if ext not in SUPPORTED_ICON_EXTENSIONS:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": f"Unsupported icon format: {ext}"}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        content_len = int(self.headers.get("Content-Length", "0"))
        if content_len <= 0 or content_len > MAX_ICON_UPLOAD_BYTES:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Icon file must be between 1 byte and 5 MB."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        CUSTOM_ICONS_DIR.mkdir(parents=True, exist_ok=True)
        dest_path = CUSTOM_ICONS_DIR / safe_name
        raw_bytes = self.rfile.read(content_len)
        dest_path.write_bytes(raw_bytes)
        icon_url = f"/custom_icons/{safe_name}"

        if object_id:
            self.state_store.apply_command({
                "action": "update_object",
                "id": object_id,
                "custom_icon_url": icon_url,
            })

        self._send_bytes(
            HTTPStatus.OK,
            json.dumps({"ok": True, "filename": safe_name, "url": icon_url}).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_assign_stem(self, cmd: Dict) -> None:
        """Assign an existing local audio file as a sound object's mono stem."""
        object_id = str(cmd.get("object_id", "")).strip()
        raw_path = str(cmd.get("path", "")).strip()
        if not object_id or not raw_path:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "object_id and path are required."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        try:
            final_path, info = prepare_mono_stem_wav(Path(raw_path), self.audio_registry)
        except Exception as err:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": str(err)}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        ok = self.state_store.assign_object_audio(
            object_id, final_path.name, str(final_path), info.preview_url
        )
        status = HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND
        self._send_bytes(
            status,
            json.dumps({"ok": ok, "asset": info.to_dict()}).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_assign_soundbed(self, cmd: Dict) -> None:
        """Assign an existing Ambisonic or stereo audio file to a soundbed slot."""
        bed_id = str(cmd.get("bed_id", "")).strip()
        raw_path = str(cmd.get("path", "")).strip()
        if not bed_id or not raw_path:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "bed_id and path are required."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        try:
            bidule_path, preview_url, channels, ambi_order, dur = prepare_soundbed_audio(
                Path(raw_path), self.audio_registry
            )
        except Exception as err:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": str(err)}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        ok = self.state_store.assign_soundbed_audio(
            bed_id, bidule_path.name, str(bidule_path), preview_url,
            channels, ambi_order, dur,
        )
        status = HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND
        self._send_bytes(
            status,
            json.dumps({
                "ok": ok,
                "filename": bidule_path.name,
                "preview_url": preview_url,
                "channels": channels,
                "ambisonic_order": ambi_order,
                "duration_sec": round(dur, 2),
            }).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_load_stem_pack(self, cmd: Dict) -> None:
        """Load a complete stem and soundbed pack (e.g. default Christmas or Natale v5)."""
        pack_id = str(cmd.get("pack_id", "")).strip()
        if not pack_id:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Missing pack_id."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        try:
            objects_data, beds_data = build_stem_pack_data(pack_id, self.audio_registry)
            self.state_store.apply_stem_pack(objects_data, beds_data)
        except Exception as err:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": str(err)}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        self._send_bytes(
            HTTPStatus.OK,
            json.dumps({
                "ok": True,
                "pack_id": pack_id,
                "objects_loaded": len(objects_data),
                "beds_loaded": len(beds_data),
            }).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def _handle_launch_soundscape_bidule(self, cmd: Dict) -> None:
        """Generate and optionally launch a live soundscape .bidule patch with MultiEncoder + AllRA."""
        export = self.state_store.get_soundscape_export_data()
        layout_name = str(cmd.get("allra_layout_file", export["allra_layout_file"])).strip()
        device_preset = _parse_audio_device_preset(
            cmd.get("audio_device_preset", export["audio_device_preset"])
        )
        custom_device = str(cmd.get("audio_device_custom", export["audio_device_custom"])).strip()
        channel_offset = max(0, int(cmd.get("audio_channel_offset", export["audio_channel_offset"]) or 0))
        decoder_order = max(0, int(cmd.get("decoder_order", export["decoder_order"]) or 0))
        launch_after = bool(cmd.get("launch", True))

        try:
            layout = _resolve_allra_layout(layout_name)
            safe_layout = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(layout.filename).stem).strip("_")[:40]
            out_path = BIDULE_GENERATED_DIR / f"live_soundscape_{safe_layout}.bidule"
            generate_soundscape_bidule_file(
                stem_specs=export["stems"],
                bed_specs=export["beds"],
                layout=layout,
                output_path=out_path,
                multiencoder_osc_port=int(export["multiencoder_osc_port"]),
                device_preset=device_preset,
                custom_device_name=custom_device,
                channel_offset=channel_offset,
                decoder_order=decoder_order if decoder_order > 0 else None,
            )
            if launch_after:
                launched, msg = launch_bidule_file(out_path)
            else:
                launched, msg = False, f"Generated {out_path.name}."
        except Exception as err:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": str(err)}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        self.state_store.set_soundscape_bidule_info(out_path, launched)
        self._send_bytes(
            HTTPStatus.OK,
            json.dumps({
                "ok": True,
                "bidule_path": str(out_path),
                "bidule_name": out_path.name,
                "launched": launched,
                "layout": layout.filename,
                "message": msg,
            }).encode("utf-8"),
            CONTENT_TYPES[".json"],
        )

    def do_POST(self) -> None:
        """Handle binary uploads, JSON commands, calibration, audio, and Bidule launch."""
        parsed = urlparse(self.path)
        if parsed.path == "/api/video/upload":
            self._handle_video_upload()
            return

        if parsed.path == "/api/audio/upload":
            self._handle_audio_upload()
            return

        if parsed.path == "/api/icons/upload":
            self._handle_icon_upload()
            return

        cmd = self._read_json_body()
        if cmd is None:
            self._send_bytes(
                HTTPStatus.BAD_REQUEST,
                json.dumps({"ok": False, "error": "Invalid or malformed JSON body."}).encode("utf-8"),
                CONTENT_TYPES[".json"],
            )
            return

        if parsed.path == "/api/calibration/update":
            self._handle_calibration_update(cmd)
            return

        if parsed.path == "/api/calibration/save":
            self._handle_calibration_save(cmd)
            return

        if parsed.path == "/api/calibration/load":
            self._handle_calibration_load(cmd)
            return

        if parsed.path == "/api/video/load":
            self._handle_video_load(cmd)
            return

        if parsed.path == "/api/video/launch_bidule":
            self._handle_launch_bidule(cmd)
            return

        if parsed.path == "/api/audio/assign_stem":
            self._handle_assign_stem(cmd)
            return

        if parsed.path == "/api/audio/assign_soundbed":
            self._handle_assign_soundbed(cmd)
            return

        if parsed.path == "/api/audio/load_pack":
            self._handle_load_stem_pack(cmd)
            return

        if parsed.path == "/api/soundscape/launch_bidule":
            self._handle_launch_soundscape_bidule(cmd)
            return

        if parsed.path != "/api/command":
            self._send_bytes(HTTPStatus.NOT_FOUND, b"Not Found", "text/plain")
            return

        result = self.state_store.apply_command(cmd)
        status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
        self._send_bytes(status, json.dumps(result).encode("utf-8"), CONTENT_TYPES[".json"])


CONTROLLER_PROFILE_DIR = "/tmp/christmas_controller_profile"


def launch_controller_window(http_port: int) -> Optional[subprocess.Popen]:
    """Open the controller in Chrome so gamepad polling survives losing window focus.

    Firefox/Safari pause the Gamepad API for unfocused windows; Chromium keeps
    polling it as long as the page is visible, which is what an operator using a
    physical controller needs while also touching Bidule or other apps.
    """
    url = f"http://127.0.0.1:{http_port}/controller"
    if not os.path.exists(CHROME_BINARY_PATH):
        webbrowser.open(url)
        return None

    cmd = [
        CHROME_BINARY_PATH,
        f"--user-data-dir={CONTROLLER_PROFILE_DIR}",
        f"--app={url}",
        "--window-position=30,30",
        "--window-size=1700,960",
        "--no-first-run",
        "--no-default-browser-check",
        "--autoplay-policy=no-user-gesture-required",
    ]
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def launch_browser_windows(mode: LaunchMode, http_port: int) -> List[subprocess.Popen]:
    """Open preview or 4 kiosk Chrome projector windows depending on LaunchMode."""
    procs: List[subprocess.Popen] = []
    if mode == LaunchMode.HEADLESS:
        return procs

    if mode == LaunchMode.PREVIEW:
        webbrowser.open(f"http://127.0.0.1:{http_port}/preview")
        controller_proc = launch_controller_window(http_port)
        if controller_proc is not None:
            procs.append(controller_proc)
        return procs

    origins = detect_projector_origins()
    if not os.path.exists(CHROME_BINARY_PATH):
        print(
            "[Launcher] Google Chrome not found; opening preview in default browser.",
            file=sys.stderr,
        )
        webbrowser.open(f"http://127.0.0.1:{http_port}/preview")
        return procs

    # Launch each projector in an isolated Chrome profile at its physical display origin.
    for spec in PROJECTOR_CONFIGS:
        pid = spec.projector_id.value
        ox, oy = origins[pid]
        profile_dir = f"/tmp/christmas_proj_profile_{pid}"
        url = f"http://127.0.0.1:{http_port}/projector/{pid}"
        cmd = [
            CHROME_BINARY_PATH,
            f"--user-data-dir={profile_dir}",
            f"--app={url}",
            "--kiosk",
            f"--window-position={ox},{oy}",
            f"--window-size={PROJECTOR_WIDTH},{PROJECTOR_HEIGHT}",
            "--no-first-run",
            "--no-default-browser-check",
            "--autoplay-policy=no-user-gesture-required",
        ]
        procs.append(
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        )

    controller_proc = launch_controller_window(http_port)
    if controller_proc is not None:
        procs.append(controller_proc)
    return procs


def parse_args() -> argparse.Namespace:
    """Parse server configuration flags."""
    parser = argparse.ArgumentParser(
        description="Real-time Tresigallo Christmas projection & spatial audio server."
    )
    parser.add_argument("--http-port", type=int, default=DEFAULT_HTTP_PORT)
    parser.add_argument("--ws-port", type=int, default=DEFAULT_WS_PORT)
    parser.add_argument("--osc-ip", type=str, default=DEFAULT_OSC_TARGET_IP)
    parser.add_argument("--osc-port", type=int, default=DEFAULT_OSC_OUT_PORT)
    parser.add_argument("--osc-in-port", type=int, default=DEFAULT_OSC_IN_PORT)
    parser.add_argument(
        "--mode",
        choices=[m.value for m in LaunchMode],
        default=LaunchMode.PREVIEW.value,
    )
    parser.add_argument(
        "--calibration",
        type=str,
        default=str(CALIBRATION_FILE_PATH),
        help="Path to calibration JSON (e.g. calibration_floor.json, mapping_floor.json, mapping.json).",
    )
    parser.add_argument(
        "--key-variant",
        choices=[v.value for v in KeyVariant],
        default=KeyVariant.AUTO.value,
        help="Key family inside mapping.json: auto, new (*_new.png), or legacy (*.png).",
    )
    parser.add_argument(
        "--overshoot",
        type=float,
        default=None,
        help="Top wall overshoot factor (default: 0.0 for walls-only, 0.3 with floor).",
    )
    return parser.parse_args()


def main() -> None:
    """Initialize calibration, OSC bridge, WebSocket hub, and HTTP server."""
    args = parse_args()
    launch_mode = LaunchMode(args.mode)
    calibration_path = Path(args.calibration).expanduser().resolve()
    key_variant = KeyVariant(args.key_variant)

    calibration = load_projector_calibrations(
        calibration_path,
        variant=key_variant,
        wall_overshoot=args.overshoot,
    )
    osc_sender = OscSender(target_ip=args.osc_ip, target_port=args.osc_port)
    state_store = EventStateStore(osc_sender=osc_sender, ws_port=args.ws_port)

    ws_hub = WebSocketHub(state_store=state_store, port=args.ws_port)
    ws_hub.start()

    osc_receiver = OscReceiver(
        port=args.osc_in_port, on_message=state_store.handle_incoming_osc
    )
    try:
        osc_receiver.start()
    except OSError as err:
        print(f"[OSC Receiver] Skipping port {args.osc_in_port}: {err}", file=sys.stderr)

    ChristmasEventHandler.calibration_data = calibration
    ChristmasEventHandler.calibration_payload = json.dumps(calibration).encode("utf-8")
    ChristmasEventHandler.state_store = state_store
    ChristmasEventHandler.ws_hub = ws_hub

    http_server = ThreadingHTTPServer(("0.0.0.0", args.http_port), ChristmasEventHandler)
    http_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    http_thread.start()

    local_ip = get_local_ip()
    print("========================================================")
    print("      TRESIGALLO CHRISTMAS EVENT SERVER RUNNING")
    print("========================================================")
    print(f"  Controller (Local) : http://127.0.0.1:{args.http_port}/controller")
    print(f"  Controller (LAN)   : http://{local_ip}:{args.http_port}/controller")
    print(f"  2x2 Preview        : http://127.0.0.1:{args.http_port}/preview")
    print(f"  Projectors         : http://127.0.0.1:{args.http_port}/projector/<1e2|3e4|5e6|7e8>")
    print(f"  WebSocket Hub      : ws://0.0.0.0:{args.ws_port}")
    print(f"  OSC Out (Bidule)   : {args.osc_ip}:{args.osc_port}")
    print(f"  OSC In             : 0.0.0.0:{args.osc_in_port}")
    print(f"  Calibration JSON   : {calibration_path.name} (variant={key_variant.value})")
    print("========================================================")

    browser_procs = launch_browser_windows(launch_mode, args.http_port)

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\nShutting down Christmas Event Server...")
    finally:
        for proc in browser_procs:
            proc.terminate()
        ws_hub.stop()
        osc_receiver.stop()
        osc_sender.close()
        http_server.shutdown()


if __name__ == "__main__":
    main()
