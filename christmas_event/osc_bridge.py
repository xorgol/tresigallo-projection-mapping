"""Zero-dependency UDP OSC sender and optional incoming OSC listener."""

import socket
import struct
import threading
from typing import Callable, List, Optional, Tuple, Union

from config import (
    BIDULE_MAX_LINEAR_GAIN,
    BiduleTransportAction,
    DEFAULT_OSC_IN_PORT,
    DEFAULT_OSC_OUT_PORT,
    DEFAULT_OSC_TARGET_IP,
    MuteState,
    OscFormat,
)


OSC_ALIGNMENT_BYTES = 4
OSC_RECV_BUFFER_BYTES = 4096
OSC_BUNDLE_HEADER = b"#bundle\0"
OSC_COMMA_BYTE = 44

OscArg = Union[float, int]


def _pad_osc_bytes(raw: bytes) -> bytes:
    """Pad an ASCII string or tag sequence with null bytes to a 4-byte boundary."""
    pad_len = OSC_ALIGNMENT_BYTES - (len(raw) % OSC_ALIGNMENT_BYTES)
    return raw + (b"\x00" * pad_len)


def encode_osc_message(address: str, value: OscArg) -> bytes:
    """Encode a single OSC message carrying either a float32 or int32 payload."""
    addr_bytes = _pad_osc_bytes(address.encode("ascii"))
    if isinstance(value, int) and not isinstance(value, bool):
        tag_bytes = _pad_osc_bytes(b",i")
        arg_bytes = struct.pack(">i", value)
        return addr_bytes + tag_bytes + arg_bytes

    tag_bytes = _pad_osc_bytes(b",f")
    arg_bytes = struct.pack(">f", float(value))
    return addr_bytes + tag_bytes + arg_bytes


def _decode_single_osc_message(data: bytes) -> Optional[Tuple[str, List[OscArg]]]:
    """Decode a single OSC datagram into (address, args) or None if malformed."""
    addr_end = data.find(b"\0")
    if addr_end == -1:
        return None

    address = data[:addr_end].decode("ascii", errors="ignore")
    offset = (addr_end + OSC_ALIGNMENT_BYTES) & ~(OSC_ALIGNMENT_BYTES - 1)

    if offset >= len(data) or data[offset] != OSC_COMMA_BYTE:
        return None

    type_end = data.find(b"\0", offset)
    if type_end == -1:
        return None

    type_tags = data[offset + 1 : type_end].decode("ascii", errors="ignore")
    offset = (type_end + OSC_ALIGNMENT_BYTES) & ~(OSC_ALIGNMENT_BYTES - 1)

    args: List[OscArg] = []
    for tag in type_tags:
        if offset + 4 > len(data):
            break
        if tag == "f":
            args.append(struct.unpack(">f", data[offset : offset + 4])[0])
            offset += 4
            continue
        if tag == "i":
            args.append(struct.unpack(">i", data[offset : offset + 4])[0])
            offset += 4

    return address, args


def decode_osc_packet(data: bytes) -> List[Tuple[str, List[OscArg]]]:
    """Decode an OSC packet or #bundle into a list of (address, args) tuples."""
    if not data.startswith(OSC_BUNDLE_HEADER):
        msg = _decode_single_osc_message(data)
        return [msg] if msg else []

    messages: List[Tuple[str, List[OscArg]]] = []
    offset = 16
    while offset + 4 <= len(data):
        elem_size = struct.unpack(">i", data[offset : offset + 4])[0]
        offset += 4
        if elem_size <= 0 or offset + elem_size > len(data):
            break
        msg = _decode_single_osc_message(data[offset : offset + elem_size])
        if msg:
            messages.append(msg)
        offset += elem_size

    return messages


class OscSender:
    """Thread-safe UDP OSC sender targeting IEM MultiEncoder or Plogue Bidule."""

    def __init__(
        self,
        target_ip: str = DEFAULT_OSC_TARGET_IP,
        target_port: int = DEFAULT_OSC_OUT_PORT,
        osc_format: OscFormat = OscFormat.IEM_FLAT_ZERO_INDEXED,
    ):
        self._lock = threading.Lock()
        self._target_ip = target_ip
        self._target_port = int(target_port)
        self._osc_format = osc_format
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def get_config(self) -> Tuple[str, int, OscFormat]:
        """Return current (target_ip, target_port, osc_format)."""
        with self._lock:
            return self._target_ip, self._target_port, self._osc_format

    def update_target(
        self,
        target_ip: str,
        target_port: int,
        osc_format: OscFormat,
    ) -> None:
        """Update destination IP, port, and OSC address format at runtime."""
        with self._lock:
            self._target_ip = str(target_ip).strip() or DEFAULT_OSC_TARGET_IP
            self._target_port = int(target_port)
            self._osc_format = osc_format

    def send_raw(self, address: str, value: OscArg) -> None:
        """Send one OSC message to the configured target."""
        packet = encode_osc_message(address, value)
        with self._lock:
            dest = (self._target_ip, self._target_port)
        try:
            self._socket.sendto(packet, dest)
        except OSError:
            pass

    def send_object_parameters(
        self,
        channel: int,
        azimuth_deg: float,
        elevation_deg: float,
        gain_db: float,
        mute_state: MuteState,
    ) -> None:
        """Broadcast a sound object's spatial and mix state using the active OSC format."""
        with self._lock:
            fmt = self._osc_format

        idx_zero = max(0, channel - 1)
        mute_int = 1 if mute_state == MuteState.MUTED else 0

        if fmt in (OscFormat.IEM_FLAT_ZERO_INDEXED, OscFormat.BOTH):
            self.send_raw(f"/MultiEncoder/azimuth{idx_zero}", float(azimuth_deg))
            self.send_raw(f"/MultiEncoder/elevation{idx_zero}", float(elevation_deg))
            self.send_raw(f"/MultiEncoder/gain{idx_zero}", float(gain_db))
            self.send_raw(f"/MultiEncoder/mute{idx_zero}", mute_int)

        if fmt in (OscFormat.SLASH_ONE_INDEXED, OscFormat.BOTH):
            self.send_raw(f"/MultiEncoder/{channel}/azimuth", float(azimuth_deg))
            self.send_raw(f"/MultiEncoder/{channel}/elevation", float(elevation_deg))
            self.send_raw(f"/MultiEncoder/{channel}/gain", float(gain_db))
            self.send_raw(f"/MultiEncoder/{channel}/mute", mute_int)

    def send_bidule_transport(self, module_name: str, playing: bool) -> None:
        """Send a Plogue Bidule Audio File Player /Play command (1 = play, 0 = stop)."""
        self.send_raw(f"/{module_name}/Play", 1 if playing else 0)

    def _send_raw_to(self, ip: str, port: int, address: str, value: OscArg) -> None:
        """Send one OSC message directly to a specific UDP target without mutating defaults."""
        packet = encode_osc_message(address, value)
        target_ip = str(ip).strip() or DEFAULT_OSC_TARGET_IP
        try:
            self._socket.sendto(packet, (target_ip, int(port)))
        except OSError:
            pass

    def send_bidule_video_command(
        self,
        ip: str,
        port: int,
        module_name: str,
        action: BiduleTransportAction,
        seek_norm: float = 0.0,
    ) -> None:
        """Send transport and seek OSC messages to Bidule's 360 video Audio File Player."""
        base = f"/{module_name}"
        if action == BiduleTransportAction.PLAY:
            self._send_raw_to(ip, port, f"{base}/Play", 1)
            return

        if action in (BiduleTransportAction.PAUSE, BiduleTransportAction.STOP):
            self._send_raw_to(ip, port, f"{base}/Play", 0)
            if action == BiduleTransportAction.STOP:
                self._send_raw_to(ip, port, f"{base}/audiofile_seek", 0)
            return

        if action == BiduleTransportAction.RESTART:
            self._send_raw_to(ip, port, f"{base}/audiofile_seek", 0)
            self._send_raw_to(ip, port, f"{base}/Play", 1)
            return

        clamped_seek = max(0.0, min(1.0, float(seek_norm)))
        seek_val: OscArg = 0 if clamped_seek <= 0.0 else clamped_seek
        self._send_raw_to(ip, port, f"{base}/audiofile_seek", seek_val)

    def send_bidule_gain(
        self,
        ip: str,
        port: int,
        module_name: str,
        linear_gain: float,
    ) -> None:
        """Send linear gain to a Bidule MultiGain module's master Param 3 (Gain_1)."""
        clamped = max(0.0, min(BIDULE_MAX_LINEAR_GAIN, float(linear_gain)))
        self._send_raw_to(ip, port, f"/{module_name}/Gain_1", clamped)

    def send_scene_rotator_yaw(
        self,
        ip: str,
        port: int,
        yaw_deg: float,
    ) -> None:
        """Send yaw rotation angle (degrees) to an IEM SceneRotator OSC receiver."""
        self._send_raw_to(ip, port, "/SceneRotator/yaw", float(yaw_deg))

    def close(self) -> None:
        """Close the underlying UDP socket."""
        try:
            self._socket.close()
        except OSError:
            pass


class OscReceiver:
    """Optional UDP OSC listener allowing external controllers to steer objects."""

    def __init__(
        self,
        port: int = DEFAULT_OSC_IN_PORT,
        on_message: Optional[Callable[[str, List[OscArg]], None]] = None,
    ):
        self.port = int(port)
        self.on_message = on_message
        self._running = False
        self._socket: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start listening on UDP 0.0.0.0:<port> in a background daemon thread."""
        self._running = True
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("0.0.0.0", self.port))

        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the OSC receiver and close its socket."""
        self._running = False
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass

    def _listen_loop(self) -> None:
        """Receive UDP datagrams and dispatch decoded OSC messages."""
        while self._running and self._socket is not None:
            try:
                data, _ = self._socket.recvfrom(OSC_RECV_BUFFER_BYTES)
            except OSError:
                break

            if not self.on_message:
                continue

            for addr, args in decode_osc_packet(data):
                if args:
                    self.on_message(addr, args)
