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

from config import (
    AUDIO_ROOT,
    BASE_DIR,
    CALIBRATION_FILE_PATH,
    DEFAULT_HTTP_PORT,
    DEFAULT_OSC_IN_PORT,
    DEFAULT_OSC_OUT_PORT,
    DEFAULT_OSC_TARGET_IP,
    DEFAULT_WS_PORT,
    LaunchMode,
    PROJECTOR_CONFIGS,
    PROJECTOR_HEIGHT,
    PROJECTOR_WIDTH,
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
from ws_hub import EventStateStore, WebSocketHub


CONTENT_TYPES: Dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wav": "audio/wav",
    ".png": "image/png",
}

CHROME_BINARY_PATH = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DISPLAYPLACER_PATH = "/opt/homebrew/bin/displayplacer"
MAX_JSON_BODY_BYTES = 1024 * 1024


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
            self.wfile.write(file_path.read_bytes())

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
            with file_path.open("rb") as fh:
                fh.seek(start)
                self.wfile.write(fh.read(length))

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

        if path.startswith("/audio/"):
            rel_name = Path(path.replace("/audio/", "", 1)).name
            self._send_file(AUDIO_ROOT / rel_name, delivery)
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

    def do_POST(self) -> None:
        """Handle JSON command and live calibration POST endpoints."""
        parsed = urlparse(self.path)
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
