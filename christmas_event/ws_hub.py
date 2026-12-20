"""Thread-safe event state manager, simulation loop, and pure-Python WebSocket hub."""

import asyncio
import base64
from dataclasses import dataclass
import hashlib
import json
import math
import struct
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from config import (
    AzimuthDirection,
    BIDULE_PLAYER_MODULE_BY_OBJECT,
    BlackoutMode,
    DEFAULT_AURORA_INTENSITY,
    DEFAULT_ROOM_YAW_OFFSET_DEG,
    DEFAULT_SNOW_INTENSITY,
    DEFAULT_SOUND_OBJECTS,
    DEFAULT_WS_PORT,
    MAX_ELEVATION_DEG,
    MAX_GAIN_DB,
    MIN_ELEVATION_DEG,
    MIN_GAIN_DB,
    MuteState,
    OrbitMode,
    OscFormat,
    SCENE_PRESETS,
    SIMULATION_DT,
    SoundObjectKind,
)
from osc_bridge import OscArg, OscSender


WEBSOCKET_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WS_OPCODE_CONT = 0x0
WS_OPCODE_TEXT = 0x1
WS_OPCODE_CLOSE = 0x8
WS_OPCODE_PING = 0x9
WS_OPCODE_PONG = 0xA
WS_FIN_BIT = 0x80
WS_MASK_BIT = 0x80
WS_PAYLOAD_EXT_16 = 126
WS_PAYLOAD_EXT_64 = 127
WS_EXT_16_THRESHOLD = 65536
WS_HANDSHAKE_MAX_BYTES = 16384

DEG_CIRCLE = 360.0
DEG_HALF_CIRCLE = 180.0
CURSOR_TIMEOUT_SEC = 12.0


def wrap_azimuth_deg(azimuth_deg: float) -> float:
    """Normalize azimuth to [-180, 180) degrees."""
    wrapped = (float(azimuth_deg) + DEG_HALF_CIRCLE) % DEG_CIRCLE - DEG_HALF_CIRCLE
    return wrapped


def clamp(value: float, low: float, high: float) -> float:
    """Clamp value to [low, high]."""
    return max(low, min(high, float(value)))


def angular_distance_deg(az1: float, el1: float, az2: float, el2: float) -> float:
    """Compute spherical great-circle angular separation in degrees."""
    r_az1, r_el1 = math.radians(az1), math.radians(el1)
    r_az2, r_el2 = math.radians(az2), math.radians(el2)
    cos_d = (
        math.sin(r_el1) * math.sin(r_el2)
        + math.cos(r_el1) * math.cos(r_el2) * math.cos(r_az1 - r_az2)
    )
    cos_d = clamp(cos_d, -1.0, 1.0)
    return math.degrees(math.acos(cos_d))


@dataclass
class SoundObjectState:
    """Live mutable state for a single Christmas sound object."""

    object_id: str
    channel: int
    name: str
    kind: SoundObjectKind
    color_hex: str
    audio_file: str
    azimuth_deg: float
    elevation_deg: float
    gain_db: float
    mute_state: MuteState
    orbit_mode: OrbitMode
    orbit_speed_deg_s: float
    energy: float = 0.5
    dirty_osc: bool = True

    def to_dict(self) -> Dict[str, Any]:
        """Serialize object state for JSON transport."""
        return {
            "id": self.object_id,
            "channel": self.channel,
            "name": self.name,
            "kind": self.kind.value,
            "color": self.color_hex,
            "audio_file": self.audio_file,
            "azimuth": round(self.azimuth_deg, 3),
            "elevation": round(self.elevation_deg, 3),
            "gain_db": round(self.gain_db, 2),
            "muted": self.mute_state == MuteState.MUTED,
            "auto_orbit": self.orbit_mode == OrbitMode.AUTO_ORBIT,
            "orbit_speed": round(self.orbit_speed_deg_s, 2),
            "energy": round(self.energy, 3),
        }


class EventStateStore:
    """Thread-safe central state for sound objects, controller reticle, and OSC."""

    def __init__(self, osc_sender: OscSender, ws_port: int = DEFAULT_WS_PORT):
        self._lock = threading.Lock()
        self._osc_sender = osc_sender
        self._ws_port = int(ws_port)

        self._objects: Dict[str, SoundObjectState] = {}
        self._channel_map: Dict[int, str] = {}
        for spec in DEFAULT_SOUND_OBJECTS:
            obj = SoundObjectState(
                object_id=spec.object_id,
                channel=spec.channel,
                name=spec.name,
                kind=spec.kind,
                color_hex=spec.color_hex,
                audio_file=spec.audio_file,
                azimuth_deg=spec.initial_azimuth_deg,
                elevation_deg=spec.initial_elevation_deg,
                gain_db=spec.initial_gain_db,
                mute_state=MuteState.ACTIVE,
                orbit_mode=spec.initial_orbit_mode,
                orbit_speed_deg_s=spec.default_orbit_speed_deg_s,
            )
            self._objects[spec.object_id] = obj
            self._channel_map[spec.channel] = spec.object_id

        self._cursor_visible = False
        self._cursor_azimuth_deg = 0.0
        self._cursor_elevation_deg = 10.0
        self._cursor_grabbed_id: Optional[str] = None
        self._cursor_source = "none"
        self._cursor_last_active = 0.0

        self._snow_intensity = DEFAULT_SNOW_INTENSITY
        self._aurora_intensity = DEFAULT_AURORA_INTENSITY
        self._blackout_mode = BlackoutMode.LIVE
        self._show_wireframe = False
        self._room_yaw_offset_deg = DEFAULT_ROOM_YAW_OFFSET_DEG
        self._azimuth_direction = AzimuthDirection.STANDARD_IEM

        self._sim_time = 0.0
        self._state_version = 1

    def get_snapshot(self) -> Dict[str, Any]:
        """Return a JSON-serializable snapshot of the complete installation state."""
        with self._lock:
            osc_ip, osc_port, osc_fmt = self._osc_sender.get_config()
            ordered_objs = sorted(self._objects.values(), key=lambda o: o.channel)
            return {
                "type": "state",
                "version": self._state_version,
                "ws_port": self._ws_port,
                "server_time": round(self._sim_time, 3),
                "objects": [obj.to_dict() for obj in ordered_objs],
                "cursor": {
                    "visible": self._cursor_visible,
                    "azimuth": round(self._cursor_azimuth_deg, 3),
                    "elevation": round(self._cursor_elevation_deg, 3),
                    "grabbed_id": self._cursor_grabbed_id,
                    "source": self._cursor_source,
                },
                "scene": {
                    "snow_intensity": round(self._snow_intensity, 3),
                    "aurora_intensity": round(self._aurora_intensity, 3),
                    "blackout": self._blackout_mode == BlackoutMode.BLACKOUT,
                    "show_wireframe": self._show_wireframe,
                    "room_yaw_offset_deg": round(self._room_yaw_offset_deg, 2),
                    "azimuth_direction": self._azimuth_direction.value,
                },
                "osc": {
                    "ip": osc_ip,
                    "port": osc_port,
                    "format": osc_fmt.value,
                },
                "presets": [
                    {"id": key, "label": val["label"]}
                    for key, val in SCENE_PRESETS.items()
                ],
            }

    def tick_simulation(self, dt: float) -> Tuple[bool, List[Tuple[int, float, float, float, MuteState]]]:
        """Advance orbiting objects, compute energy pulses, and collect dirty OSC updates."""
        osc_updates: List[Tuple[int, float, float, float, MuteState]] = []
        now = time.monotonic()

        with self._lock:
            self._sim_time += dt

            if (
                self._cursor_visible
                and self._cursor_grabbed_id is None
                and (now - self._cursor_last_active) > CURSOR_TIMEOUT_SEC
            ):
                self._cursor_visible = False

            for obj in self._objects.values():
                if (
                    obj.orbit_mode == OrbitMode.AUTO_ORBIT
                    and obj.object_id != self._cursor_grabbed_id
                ):
                    obj.azimuth_deg = wrap_azimuth_deg(
                        obj.azimuth_deg + obj.orbit_speed_deg_s * dt
                    )
                    obj.dirty_osc = True

                # Smooth procedural activity envelope scaled by channel gain & mute state.
                gain_linear = 0.0 if obj.mute_state == MuteState.MUTED else clamp(
                    (obj.gain_db - MIN_GAIN_DB) / (MAX_GAIN_DB - MIN_GAIN_DB), 0.1, 1.0
                )
                phase = self._sim_time * (1.6 + 0.37 * obj.channel) + obj.channel * 1.1
                obj.energy = gain_linear * (0.65 + 0.35 * math.sin(phase))

                if obj.dirty_osc:
                    osc_updates.append(
                        (
                            obj.channel,
                            obj.azimuth_deg,
                            obj.elevation_deg,
                            obj.gain_db,
                            obj.mute_state,
                        )
                    )
                    obj.dirty_osc = False

            self._state_version += 1

        for ch, az, el, gain_db, mute in osc_updates:
            self._osc_sender.send_object_parameters(ch, az, el, gain_db, mute)

        return True, osc_updates

    def handle_incoming_osc(self, address: str, args: List[OscArg]) -> None:
        """Apply incoming IEM MultiEncoder OSC messages to matching channels."""
        parts = [p for p in address.split("/") if p]
        if not parts:
            return

        channel_id: Optional[int] = None
        param: Optional[str] = None

        if len(parts) >= 3 and parts[-1].lower() in ("azimuth", "elevation", "gain", "mute"):
            if parts[-2].isdigit():
                channel_id = int(parts[-2])
                param = parts[-1].lower()
        else:
            last = parts[-1].lower()
            for prefix in ("azimuth", "elevation", "gain", "mute"):
                if last.startswith(prefix) and last[len(prefix) :].isdigit():
                    channel_id = int(last[len(prefix) :]) + 1
                    param = prefix
                    break

        if channel_id is None or param is None or channel_id not in self._channel_map:
            return

        obj_id = self._channel_map[channel_id]
        val = float(args[0])
        with self._lock:
            obj = self._objects[obj_id]
            if param == "azimuth":
                obj.azimuth_deg = wrap_azimuth_deg(val)
            elif param == "elevation":
                obj.elevation_deg = clamp(val, MIN_ELEVATION_DEG, MAX_ELEVATION_DEG)
            elif param == "gain":
                obj.gain_db = clamp(val, MIN_GAIN_DB, MAX_GAIN_DB)
            elif param == "mute":
                obj.mute_state = MuteState.MUTED if val >= 0.5 else MuteState.ACTIVE
            self._state_version += 1

    def apply_command(self, cmd: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and apply an operator/controller command, then flush OSC."""
        action = str(cmd.get("action", "")).strip()
        if not action:
            return {"ok": False, "error": "Missing command action."}

        osc_to_send: List[Tuple[int, float, float, float, MuteState]] = []

        with self._lock:
            if action == "move_object":
                self._cmd_move_object(cmd)
            elif action == "update_object":
                self._cmd_update_object(cmd)
            elif action == "solo_object":
                self._cmd_solo_object(cmd)
            elif action == "set_cursor":
                self._cmd_set_cursor(cmd)
            elif action == "grab_nearest":
                self._cmd_grab_nearest(cmd)
            elif action == "grab_object":
                self._cmd_grab_object(cmd)
            elif action == "release_object":
                self._cursor_grabbed_id = None
            elif action == "update_scene":
                self._cmd_update_scene(cmd)
            elif action == "apply_preset":
                self._cmd_apply_preset(cmd)
            elif action == "update_osc":
                self._cmd_update_osc(cmd)
            elif action == "bidule_transport":
                self._cmd_bidule_transport(cmd)
            else:
                return {"ok": False, "error": f"Unknown action: {action}"}

            self._state_version += 1
            for obj in self._objects.values():
                if obj.dirty_osc:
                    osc_to_send.append(
                        (
                            obj.channel,
                            obj.azimuth_deg,
                            obj.elevation_deg,
                            obj.gain_db,
                            obj.mute_state,
                        )
                    )
                    obj.dirty_osc = False

        for ch, az, el, gain_db, mute in osc_to_send:
            self._osc_sender.send_object_parameters(ch, az, el, gain_db, mute)

        return {"ok": True, "state": self.get_snapshot()}

    def _cmd_move_object(self, cmd: Dict[str, Any]) -> None:
        obj_id = cmd.get("id")
        if obj_id not in self._objects:
            return
        obj = self._objects[obj_id]
        if "azimuth" in cmd:
            obj.azimuth_deg = wrap_azimuth_deg(float(cmd["azimuth"]))
        if "elevation" in cmd:
            obj.elevation_deg = clamp(
                float(cmd["elevation"]), MIN_ELEVATION_DEG, MAX_ELEVATION_DEG
            )
        obj.dirty_osc = True

    def _cmd_update_object(self, cmd: Dict[str, Any]) -> None:
        obj_id = cmd.get("id")
        if obj_id not in self._objects:
            return
        obj = self._objects[obj_id]
        if "gain_db" in cmd:
            obj.gain_db = clamp(float(cmd["gain_db"]), MIN_GAIN_DB, MAX_GAIN_DB)
        if "muted" in cmd:
            obj.mute_state = MuteState.MUTED if bool(cmd["muted"]) else MuteState.ACTIVE
        if "auto_orbit" in cmd:
            obj.orbit_mode = (
                OrbitMode.AUTO_ORBIT if bool(cmd["auto_orbit"]) else OrbitMode.MANUAL
            )
        if "orbit_speed" in cmd:
            obj.orbit_speed_deg_s = clamp(float(cmd["orbit_speed"]), -60.0, 60.0)
        obj.dirty_osc = True

    def _cmd_solo_object(self, cmd: Dict[str, Any]) -> None:
        target_id = cmd.get("id")
        if target_id not in self._objects:
            return
        others_muted = all(
            o.mute_state == MuteState.MUTED
            for oid, o in self._objects.items()
            if oid != target_id
        )
        for oid, obj in self._objects.items():
            if others_muted:
                obj.mute_state = MuteState.ACTIVE
            else:
                obj.mute_state = (
                    MuteState.ACTIVE if oid == target_id else MuteState.MUTED
                )
            obj.dirty_osc = True

    def _cmd_set_cursor(self, cmd: Dict[str, Any]) -> None:
        self._cursor_visible = bool(cmd.get("visible", True))
        self._cursor_source = str(cmd.get("source", "controller"))
        self._cursor_last_active = time.monotonic()

        if "azimuth" in cmd:
            self._cursor_azimuth_deg = wrap_azimuth_deg(float(cmd["azimuth"]))
        if "elevation" in cmd:
            self._cursor_elevation_deg = clamp(
                float(cmd["elevation"]), MIN_ELEVATION_DEG, MAX_ELEVATION_DEG
            )

        if self._cursor_grabbed_id and self._cursor_grabbed_id in self._objects:
            grabbed = self._objects[self._cursor_grabbed_id]
            grabbed.azimuth_deg = self._cursor_azimuth_deg
            grabbed.elevation_deg = self._cursor_elevation_deg
            grabbed.dirty_osc = True

    def _cmd_grab_nearest(self, cmd: Dict[str, Any]) -> None:
        max_radius = float(cmd.get("max_angle_deg", 38.0))
        best_id: Optional[str] = None
        best_dist = max_radius

        for obj in self._objects.values():
            dist = angular_distance_deg(
                self._cursor_azimuth_deg,
                self._cursor_elevation_deg,
                obj.azimuth_deg,
                obj.elevation_deg,
            )
            if dist <= best_dist:
                best_dist = dist
                best_id = obj.object_id

        self._cursor_grabbed_id = best_id
        self._cursor_last_active = time.monotonic()
        self._cursor_visible = True

    def _cmd_grab_object(self, cmd: Dict[str, Any]) -> None:
        obj_id = cmd.get("id")
        if obj_id not in self._objects:
            self._cursor_grabbed_id = None
            return
        obj = self._objects[obj_id]
        self._cursor_grabbed_id = obj_id
        self._cursor_azimuth_deg = obj.azimuth_deg
        self._cursor_elevation_deg = obj.elevation_deg
        self._cursor_visible = True
        self._cursor_last_active = time.monotonic()

    def _cmd_update_scene(self, cmd: Dict[str, Any]) -> None:
        if "snow_intensity" in cmd:
            self._snow_intensity = clamp(float(cmd["snow_intensity"]), 0.0, 1.0)
        if "aurora_intensity" in cmd:
            self._aurora_intensity = clamp(float(cmd["aurora_intensity"]), 0.0, 1.0)
        if "blackout" in cmd:
            self._blackout_mode = (
                BlackoutMode.BLACKOUT if bool(cmd["blackout"]) else BlackoutMode.LIVE
            )
        if "show_wireframe" in cmd:
            self._show_wireframe = bool(cmd["show_wireframe"])
        if "room_yaw_offset_deg" in cmd:
            self._room_yaw_offset_deg = wrap_azimuth_deg(float(cmd["room_yaw_offset_deg"]))
        if "azimuth_direction" in cmd:
            raw_dir = str(cmd["azimuth_direction"])
            self._azimuth_direction = (
                AzimuthDirection.INVERTED
                if raw_dir == AzimuthDirection.INVERTED.value
                else AzimuthDirection.STANDARD_IEM
            )

    def _cmd_apply_preset(self, cmd: Dict[str, Any]) -> None:
        preset_id = str(cmd.get("preset_id", ""))
        preset = SCENE_PRESETS.get(preset_id)
        if not preset:
            return

        self._snow_intensity = float(preset["snow_intensity"])
        self._aurora_intensity = float(preset["aurora_intensity"])
        self._blackout_mode = BlackoutMode.LIVE
        self._cursor_grabbed_id = None

        for obj_id, cfg in preset["objects"].items():
            if obj_id not in self._objects:
                continue
            obj = self._objects[obj_id]
            obj.azimuth_deg = wrap_azimuth_deg(float(cfg["azimuth"]))
            obj.elevation_deg = clamp(
                float(cfg["elevation"]), MIN_ELEVATION_DEG, MAX_ELEVATION_DEG
            )
            obj.gain_db = clamp(float(cfg["gain_db"]), MIN_GAIN_DB, MAX_GAIN_DB)
            obj.mute_state = MuteState.MUTED if cfg["muted"] else MuteState.ACTIVE
            obj.orbit_mode = OrbitMode.AUTO_ORBIT if cfg["auto_orbit"] else OrbitMode.MANUAL
            obj.dirty_osc = True

    def _cmd_update_osc(self, cmd: Dict[str, Any]) -> None:
        ip = str(cmd.get("ip", self._osc_sender.get_config()[0]))
        port = int(cmd.get("port", self._osc_sender.get_config()[1]))
        fmt_raw = str(cmd.get("format", self._osc_sender.get_config()[2].value))
        fmt = OscFormat.IEM_FLAT_ZERO_INDEXED
        for candidate in OscFormat:
            if candidate.value == fmt_raw:
                fmt = candidate
                break

        self._osc_sender.update_target(ip, port, fmt)
        for obj in self._objects.values():
            obj.dirty_osc = True

    def _cmd_bidule_transport(self, cmd: Dict[str, Any]) -> None:
        """Start or stop the Plogue Bidule Audio File Players via OSC /Play."""
        playing = str(cmd.get("transport", "play")).strip().lower() != "stop"
        target_id = cmd.get("id")
        object_ids = (
            [target_id] if target_id in self._objects else list(self._objects.keys())
        )
        for obj_id in object_ids:
            module_name = BIDULE_PLAYER_MODULE_BY_OBJECT.get(obj_id)
            if module_name:
                self._osc_sender.send_bidule_transport(module_name, playing)


def _encode_ws_frame(opcode: int, payload: bytes) -> bytes:
    """Encode an unmasked server-to-client WebSocket frame."""
    header = bytearray([WS_FIN_BIT | opcode])
    length = len(payload)

    if length < WS_PAYLOAD_EXT_16:
        header.append(length)
    elif length < WS_EXT_16_THRESHOLD:
        header.append(WS_PAYLOAD_EXT_16)
        header.extend(struct.pack(">H", length))
    else:
        header.append(WS_PAYLOAD_EXT_64)
        header.extend(struct.pack(">Q", length))

    return bytes(header) + payload


async def _read_ws_frame(reader: asyncio.StreamReader) -> Optional[Tuple[int, bytes]]:
    """Read and unmask a single client-to-server WebSocket frame."""
    try:
        header = await reader.readexactly(2)
    except (asyncio.IncompleteReadError, ConnectionError, OSError):
        return None

    opcode = header[0] & 0x0F
    is_masked = (header[1] & WS_MASK_BIT) != 0
    length = header[1] & 0x7F

    try:
        if length == WS_PAYLOAD_EXT_16:
            length = struct.unpack(">H", await reader.readexactly(2))[0]
        elif length == WS_PAYLOAD_EXT_64:
            length = struct.unpack(">Q", await reader.readexactly(8))[0]

        mask_key = await reader.readexactly(4) if is_masked else b""
        payload = await reader.readexactly(length)
    except (asyncio.IncompleteReadError, ConnectionError, OSError):
        return None

    if is_masked:
        payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

    return opcode, payload


class WebSocketHub:
    """Pure-Python asyncio RFC 6455 WebSocket broadcast server."""

    def __init__(self, state_store: EventStateStore, port: int = DEFAULT_WS_PORT):
        self.state_store = state_store
        self.port = int(port)
        self._clients: Set[asyncio.StreamWriter] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event: Optional[asyncio.Event] = None

    def start(self) -> None:
        """Launch the asyncio WebSocket server + 60 Hz state broadcast loop."""
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Signal the asyncio loop to terminate cleanly."""
        if self._loop and self._stop_event:
            self._loop.call_soon_threadsafe(self._stop_event.set)

    def broadcast_json(self, payload: Dict[str, Any]) -> None:
        """Thread-safely broadcast an arbitrary JSON payload to all connected clients."""
        if not self._loop or not self._clients:
            return
        frame = _encode_ws_frame(WS_OPCODE_TEXT, json.dumps(payload).encode("utf-8"))
        self._loop.call_soon_threadsafe(
            lambda: asyncio.create_task(self._send_frame_to_all(frame))
        )

    async def _send_frame_to_all(self, frame: bytes) -> None:
        """Send an encoded WebSocket frame to every live client, pruning dead sockets."""
        dead_clients: List[asyncio.StreamWriter] = []
        for client in list(self._clients):
            try:
                client.write(frame)
                await client.drain()
            except (ConnectionError, OSError):
                dead_clients.append(client)

        for dead in dead_clients:
            self._clients.discard(dead)

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._stop_event = asyncio.Event()
        self._loop.run_until_complete(self._serve())

    async def _serve(self) -> None:
        server = await asyncio.start_server(
            self._handle_client, host="0.0.0.0", port=self.port
        )
        broadcast_task = asyncio.create_task(self._broadcast_loop())
        if self._stop_event is not None:
            await self._stop_event.wait()

        broadcast_task.cancel()
        server.close()
        await server.wait_closed()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Perform HTTP->WebSocket upgrade handshake and process incoming commands."""
        try:
            raw_req = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
            writer.close()
            return

        req_text = raw_req.decode("utf-8", errors="ignore")
        ws_key: Optional[str] = None
        for line in req_text.split("\r\n"):
            if ":" not in line:
                continue
            name, val = line.split(":", 1)
            if name.strip().lower() == "sec-websocket-key":
                ws_key = val.strip()
                break

        if not ws_key:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            writer.close()
            return

        accept_digest = hashlib.sha1((ws_key + WEBSOCKET_GUID).encode("ascii")).digest()
        accept_val = base64.b64encode(accept_digest).decode("ascii")
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_val}\r\n\r\n"
        )
        writer.write(handshake.encode("ascii"))
        await writer.drain()

        self._clients.add(writer)
        try:
            initial = json.dumps(self.state_store.get_snapshot()).encode("utf-8")
            writer.write(_encode_ws_frame(WS_OPCODE_TEXT, initial))
            await writer.drain()

            while True:
                frame = await _read_ws_frame(reader)
                if frame is None:
                    break
                opcode, payload = frame

                if opcode == WS_OPCODE_CLOSE:
                    writer.write(_encode_ws_frame(WS_OPCODE_CLOSE, b""))
                    await writer.drain()
                    break
                if opcode == WS_OPCODE_PING:
                    writer.write(_encode_ws_frame(WS_OPCODE_PONG, payload))
                    await writer.drain()
                    continue
                if opcode not in (WS_OPCODE_TEXT, WS_OPCODE_CONT):
                    continue

                try:
                    cmd = json.loads(payload.decode("utf-8"))
                    if isinstance(cmd, dict):
                        self.state_store.apply_command(cmd)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass
        except (ConnectionError, OSError):
            pass
        finally:
            self._clients.discard(writer)
            try:
                writer.close()
            except OSError:
                pass

    async def _broadcast_loop(self) -> None:
        """Advance state simulation at ~60 Hz and broadcast to all connected clients."""
        last_time = time.monotonic()

        while self._stop_event is not None and not self._stop_event.is_set():
            now = time.monotonic()
            dt = clamp(now - last_time, 0.001, 0.1)
            last_time = now

            self.state_store.tick_simulation(dt)

            if self._clients:
                payload = json.dumps(self.state_store.get_snapshot()).encode("utf-8")
                frame = _encode_ws_frame(WS_OPCODE_TEXT, payload)
                dead_clients: List[asyncio.StreamWriter] = []

                for client in list(self._clients):
                    try:
                        client.write(frame)
                        await client.drain()
                    except (ConnectionError, OSError):
                        dead_clients.append(client)

                for dead in dead_clients:
                    self._clients.discard(dead)

            await asyncio.sleep(SIMULATION_DT)
