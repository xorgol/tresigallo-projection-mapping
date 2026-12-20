#!/usr/bin/env python3
"""
Ambisonics to Projector Mapping Bridge for IEM MultiEncoder.

Listens to OSC messages from the IEM MultiEncoder plug-in, converts spherical
Ambisonics audio source positions (azimuth, elevation) into angularly correspondent
physical room coordinates, and projects real-time visual markers onto the calibrated
4-projector setup (or a unified preview window).
"""

import os
import sys
import json
import math
import time
import socket
import struct
import threading
from enum import Enum, auto
from typing import Dict, List, Tuple, Optional

import tkinter as tk


# =====================================================================
# 1. ENUMS & CONFIGURATION CONSTANTS
# =====================================================================

class ProjectorId(Enum):
    """Identifier for the 4 physical dual-wall projector feeds."""
    PROJ_1E2 = "1e2"
    PROJ_3E4 = "3e4"
    PROJ_5E6 = "5e6"
    PROJ_7E8 = "7e8"


class WallSubFace(Enum):
    """Sub-face assignment for a projector feed (left wall or right wall)."""
    LEFT = "left_wall"
    RIGHT = "right_wall"


class SurfaceType(Enum):
    """Type of physical architectural surface intersected by the source ray."""
    WALL = auto()
    FLOOR = auto()
    CEILING = auto()
    OUT_OF_BOUNDS = auto()


class DisplayMode(Enum):
    """Window display mode."""
    COMPOSITE_PREVIEW = auto()
    MULTI_SCREEN_FULLSCREEN = auto()


class RenderStyle(Enum):
    """Visual marker style for the projected source."""
    GLOW_SPOT = auto()
    RETICLE = auto()
    PULSING_RING = auto()


class OscChannelPattern(Enum):
    """Supported OSC address formatting patterns for IEM MultiEncoder."""
    INDEXED_PATH = auto()   # e.g., /MultiEncoder/1/azimuth
    INDEXED_NAME = auto()   # e.g., /MultiEncoder/azimuth0


# Physical room and optical calibration constants
ROOM_WALL_COUNT = 8
WALL_SPAN_ANGLE_DEG = 360.0 / ROOM_WALL_COUNT  # 45.0 degrees per wall
WALL_HALF_ANGLE_DEG = WALL_SPAN_ANGLE_DEG / 2.0  # 22.5 degrees

V_FOV_DEG = 80.0
YAW_OFFSET_DEG = -157.5
AMBISONIC_AZIMUTH_OFFSET_DEG = 0.0  # Rotates Ambisonics frame to room front

PROJECTOR_WIDTH = 1920
PROJECTOR_HEIGHT = 1080
WALL_OVERSHOOT_FACTOR = 0.3  # Walls extend 30% above calibrated top corners

DEFAULT_OSC_BIND_IP = "0.0.0.0"
DEFAULT_OSC_PORT = 9002  # Default listening port for IEM OSC messages
FRAME_RATE_HZ = 60
UI_REFRESH_INTERVAL_MS = int(1000.0 / FRAME_RATE_HZ)

# Distinct vibrant colors for audio source channels
SOURCE_PALETTE: List[str] = [
    "#FF3366",  # Source 1: Vivid Magenta-Red
    "#33CCFF",  # Source 2: Electric Cyan
    "#33FF66",  # Source 3: Neon Green
    "#FFCC00",  # Source 4: Bright Gold
    "#CC33FF",  # Source 5: Purple
    "#FF9933",  # Source 6: Warm Amber
    "#00FFFF",  # Source 7: Aqua
    "#FF66CC",  # Source 8: Rose
]


# =====================================================================
# 2. HOMOGRAPHY & PERSPECTIVE WARPING
# =====================================================================

class PerspectiveQuadTransformer:
    """
    Computes an exact closed-form projective transformation mapping
    normalized unit-square wall UV coordinates [0, 1]x[0, 1] to arbitrary
    projector quad pixel coordinates (P0, P1, P2, P3).
    """

    def __init__(self, corners: List[Tuple[float, float]]):
        if len(corners) != 4:
            raise ValueError("Exactly 4 corners required: [TL, TR, BR, BL]")

        p0, p1, p2, p3 = corners
        x0, y0 = float(p0[0]), float(p0[1])
        x1, y1 = float(p1[0]), float(p1[1])
        x2, y2 = float(p2[0]), float(p2[1])
        x3, y3 = float(p3[0]), float(p3[1])

        dx1 = x1 - x2
        dx2 = x3 - x2
        dy1 = y1 - y2
        dy2 = y3 - y2

        sx = x0 - x1 + x2 - x3
        sy = y0 - y1 + y2 - y3

        det = dx1 * dy2 - dx2 * dy1

        # Check for non-perspective (affine) quad
        if abs(det) < 1e-9:
            self.g = 0.0
            self.h = 0.0
            self.a = x1 - x0
            self.b = x3 - x0
            self.c = x0
            self.d = y1 - y0
            self.e = y3 - y0
            self.f = y0
            return

        self.g = (sx * dy2 - sy * dx2) / det
        self.h = (dx1 * sy - dy1 * sx) / det
        self.a = x1 - x0 + self.g * x1
        self.b = x3 - x0 + self.h * x3
        self.c = x0
        self.d = y1 - y0 + self.g * y1
        self.e = y3 - y0 + self.h * y3
        self.f = y0

    def transform_uv_to_pixel(self, u: float, v: float) -> Tuple[float, float]:
        """Transforms normalized wall (u, v) coordinates to projector pixels (x, y)."""
        w = self.g * u + self.h * v + 1.0
        if abs(w) < 1e-9:
            w = 1e-6

        px = (self.a * u + self.b * v + self.c) / w
        py = (self.d * u + self.e * v + self.f) / w
        return px, py


# =====================================================================
# 3. ROOM GEOMETRY & ANGULAR MAPPING
# =====================================================================

class ProjectedFootprint:
    """Represents a projected spot on a specific projector."""

    def __init__(
        self,
        projector_id: ProjectorId,
        pixel_x: float,
        pixel_y: float,
        surface_type: SurfaceType,
        normalized_u: float,
        normalized_v: float,
        alpha_intensity: float
    ):
        self.projector_id = projector_id
        self.pixel_x = pixel_x
        self.pixel_y = pixel_y
        self.surface_type = surface_type
        self.normalized_u = normalized_u
        self.normalized_v = normalized_v
        self.alpha_intensity = alpha_intensity


class RoomGeometryEngine:
    """
    Translates Ambisonic spherical angles to physical room wall and floor
    coordinates, evaluating projector pixel locations via calibrated homographies.
    """

    def __init__(self, calibration_data: Optional[Dict] = None):
        self.calibration_data = calibration_data or {}
        self.transformers: Dict[Tuple[ProjectorId, WallSubFace], PerspectiveQuadTransformer] = {}
        self._initialize_transformers()

    def _get_default_corners(self, projector_id: ProjectorId, sub_face: WallSubFace) -> List[Tuple[float, float]]:
        """Provides default wall quad corners when calibration file is unavailable."""
        # Projector width: 1920, height: 1080.
        # Left wall spans X from 0 to 960; Right wall spans X from 960 to 1920.
        is_left_sub_face = (sub_face == WallSubFace.LEFT)
        x_min = 0.0 if is_left_sub_face else 960.0
        x_max = 960.0 if is_left_sub_face else 1920.0
        y_top = 80.0
        y_bottom = 1000.0

        return [
            (x_min, y_top),
            (x_max, y_top),
            (x_max, y_bottom),
            (x_min, y_bottom)
        ]

    def _initialize_transformers(self) -> None:
        """Initializes perspective transformers for all 8 wall segments."""
        side_keys = {
            ProjectorId.PROJ_1E2: ["1e2_new.png", "1e2.png", "1e2"],
            ProjectorId.PROJ_3E4: ["3e4_new.png", "3e4.png", "3e4"],
            ProjectorId.PROJ_5E6: ["5e6_new.png", "5e6.png", "5e6"],
            ProjectorId.PROJ_7E8: ["7e8_new.png", "7e8.png", "7e8"],
        }

        for proj_id, keys in side_keys.items():
            proj_data = None
            for key in keys:
                if key in self.calibration_data:
                    proj_data = self.calibration_data[key]
                    break

            for sub_face in [WallSubFace.LEFT, WallSubFace.RIGHT]:
                face_key = sub_face.value
                corners = None

                if proj_data and face_key in proj_data:
                    raw_corners = proj_data[face_key]
                    if len(raw_corners) == 4:
                        corners = [(float(pt[0]), float(pt[1])) for pt in raw_corners]

                if not corners:
                    corners = self._get_default_corners(proj_id, sub_face)

                self.transformers[(proj_id, sub_face)] = PerspectiveQuadTransformer(corners)

    def map_ambisonic_direction(
        self,
        azimuth_deg: float,
        elevation_deg: float
    ) -> List[ProjectedFootprint]:
        """
        Converts Ambisonic (azimuth, elevation) to projector screen pixel coordinates.
        Supports seamless cross-wall and cross-projector rendering.
        """
        # 1. Align Ambisonics frame with room orientation
        # IEM convention: Front is 0, Left is +90, Right is -90.
        # In our room mapping, angle increases clockwise/yaw-matched.
        effective_azimuth = (azimuth_deg + AMBISONIC_AZIMUTH_OFFSET_DEG) % 360.0
        if effective_azimuth < 0:
            effective_azimuth += 360.0

        clamped_elevation = max(-89.9, min(89.9, elevation_deg))

        # 2. Determine which of the 8 wall sectors contains the ray
        wall_sector_index = int(effective_azimuth // WALL_SPAN_ANGLE_DEG)  # 0 to 7
        wall_center_angle_deg = (wall_sector_index + 0.5) * WALL_SPAN_ANGLE_DEG

        delta_azimuth_deg = effective_azimuth - wall_center_angle_deg
        delta_azimuth_rad = math.radians(delta_azimuth_deg)
        elevation_rad = math.radians(clamped_elevation)

        # 3. Ray intersection with the wall plane at normalized distance = 1.0
        tan_half_wall = math.tan(math.radians(WALL_HALF_ANGLE_DEG))
        tan_half_v_fov = math.tan(math.radians(V_FOV_DEG / 2.0))

        x_local = math.tan(delta_azimuth_rad)
        wall_distance = 1.0 / math.cos(delta_azimuth_rad)
        y_local = wall_distance * math.tan(elevation_rad)

        # 4. Normalized wall coordinates (u, v)
        u_norm = 0.5 + (x_local / (2.0 * tan_half_wall))
        v_norm = 0.5 - (y_local / (2.0 * tan_half_v_fov))

        footprints: List[ProjectedFootprint] = []

        # Map wall sector index to projector and sub-face
        wall_mappings = [
            (ProjectorId.PROJ_1E2, WallSubFace.LEFT),   # Wall 1: Center 22.5 deg
            (ProjectorId.PROJ_1E2, WallSubFace.RIGHT),  # Wall 2: Center 67.5 deg
            (ProjectorId.PROJ_3E4, WallSubFace.LEFT),   # Wall 3: Center 112.5 deg
            (ProjectorId.PROJ_3E4, WallSubFace.RIGHT),  # Wall 4: Center 157.5 deg
            (ProjectorId.PROJ_5E6, WallSubFace.LEFT),   # Wall 5: Center 202.5 deg
            (ProjectorId.PROJ_5E6, WallSubFace.RIGHT),  # Wall 6: Center 247.5 deg
            (ProjectorId.PROJ_7E8, WallSubFace.LEFT),   # Wall 7: Center 292.5 deg
            (ProjectorId.PROJ_7E8, WallSubFace.RIGHT),  # Wall 8: Center 337.5 deg
        ]

        proj_id, sub_face = wall_mappings[wall_sector_index]
        transformer = self.transformers.get((proj_id, sub_face))
        if not transformer:
            return footprints

        # Check if ray hits the wall (within horizontal span and vertical range)
        is_on_wall = (0.0 <= u_norm <= 1.0) and (-WALL_OVERSHOOT_FACTOR <= v_norm <= 1.0)

        # Fade top overshoot seamlessly
        alpha = 1.0
        if v_norm < 0.0:
            alpha = max(0.0, min(1.0, (v_norm + WALL_OVERSHOOT_FACTOR) / WALL_OVERSHOOT_FACTOR))

        if is_on_wall:
            px, py = transformer.transform_uv_to_pixel(u_norm, v_norm)
            footprints.append(ProjectedFootprint(
                projector_id=proj_id,
                pixel_x=px,
                pixel_y=py,
                surface_type=SurfaceType.WALL,
                normalized_u=u_norm,
                normalized_v=v_norm,
                alpha_intensity=alpha
            ))

        return footprints


# =====================================================================
# 4. AUDIO SOURCE STATE & IEM OSC SERVER
# =====================================================================

class TrackedAudioSource:
    """Thread-safe representation of an audio source position and visual style."""

    def __init__(self, channel_id: int, color_hex: str):
        self.channel_id = channel_id
        self.azimuth_deg = 0.0
        self.elevation_deg = 0.0
        self.gain = 1.0
        self.color_hex = color_hex
        self.last_update_time = time.time()
        self.is_active = True
        self.lock = threading.Lock()

    def update_position(self, azimuth: Optional[float] = None, elevation: Optional[float] = None) -> None:
        """Updates spherical coordinates."""
        with self.lock:
            if azimuth is not None:
                self.azimuth_deg = float(azimuth)
            if elevation is not None:
                self.elevation_deg = float(elevation)
            self.last_update_time = time.time()
            self.is_active = True

    def get_coordinates(self) -> Tuple[float, float, float]:
        """Returns (azimuth_deg, elevation_deg, gain)."""
        with self.lock:
            return self.azimuth_deg, self.elevation_deg, self.gain


class SourceStateManager:
    """Central store for all tracked IEM Ambisonic audio sources."""

    def __init__(self):
        self.sources: Dict[int, TrackedAudioSource] = {}
        self.lock = threading.Lock()

    def get_or_create_source(self, channel_id: int) -> TrackedAudioSource:
        """Retrieves or creates a source tracker for the specified channel."""
        with self.lock:
            if channel_id in self.sources:
                return self.sources[channel_id]

            color_index = (channel_id - 1) % len(SOURCE_PALETTE)
            color_hex = SOURCE_PALETTE[color_index]
            new_source = TrackedAudioSource(channel_id, color_hex)
            self.sources[channel_id] = new_source
            return new_source

    def get_all_active_sources(self) -> List[TrackedAudioSource]:
        """Returns a list of all currently tracked sources."""
        with self.lock:
            return list(self.sources.values())


class IemOscListener:
    """
    Zero-dependency UDP OSC server that decodes incoming messages from
    the IEM MultiEncoder plug-in and updates source coordinates.
    """

    def __init__(self, ip: str, port: int, state_manager: SourceStateManager):
        self.ip = ip
        self.port = port
        self.state_manager = state_manager
        self.is_running = False
        self.socket: Optional[socket.socket] = None
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Starts the OSC listener on a background thread."""
        self.is_running = True
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind((self.ip, self.port))

        self.thread = threading.Thread(target=self._listen_loop, daemon=True)
        self.thread.start()
        print(f"[OSC Listener] Listening for IEM MultiEncoder on {self.ip}:{self.port}")

    def stop(self) -> None:
        """Stops the listener and closes network sockets."""
        self.is_running = False
        if self.socket:
            try:
                self.socket.close()
            except Exception:
                pass

    def _listen_loop(self) -> None:
        """Continuously receives and parses OSC datagrams."""
        while self.is_running:
            try:
                if not self.socket:
                    break
                data, _ = self.socket.recvfrom(4096)
                self._dispatch_packet(data)
            except (socket.error, OSError):
                if not self.is_running:
                    break
            except Exception as err:
                print(f"[OSC Listener] Packet parse warning: {err}")

    def _dispatch_packet(self, data: bytes) -> None:
        """Dispatches an OSC packet or nested bundle."""
        if data.startswith(b"#bundle\0"):
            offset = 16
            while offset + 4 <= len(data):
                elem_size = struct.unpack(">i", data[offset:offset+4])[0]
                offset += 4
                if offset + elem_size <= len(data):
                    self._dispatch_single_message(data[offset:offset+elem_size])
                offset += elem_size
            return

        self._dispatch_single_message(data)

    def _dispatch_single_message(self, data: bytes) -> None:
        """Parses a single OSC message and routes IEM coordinates."""
        addr_end = data.find(b"\0")
        if addr_end == -1:
            return

        address = data[:addr_end].decode("ascii", errors="ignore")
        offset = (addr_end + 4) & ~3

        if offset >= len(data) or data[offset] != 44:  # 44 is ','
            return

        type_end = data.find(b"\0", offset)
        if type_end == -1:
            return

        type_tags = data[offset+1:type_end].decode("ascii", errors="ignore")
        offset = (type_end + 4) & ~3

        args = []
        for tag in type_tags:
            if tag == "f":
                if offset + 4 <= len(data):
                    val = struct.unpack(">f", data[offset:offset+4])[0]
                    args.append(val)
                    offset += 4
            elif tag == "i":
                if offset + 4 <= len(data):
                    val = struct.unpack(">i", data[offset:offset+4])[0]
                    args.append(val)
                    offset += 4

        if not args:
            return

        self._handle_iem_message(address, args)

    def _handle_iem_message(self, address: str, args: List[float]) -> None:
        """
        Parses IEM MultiEncoder OSC patterns:
        - /MultiEncoder/[channel]/azimuth <float>
        - /MultiEncoder/[channel]/elevation <float>
        - /MultiEncoder/azimuth[channel] <float>
        - /MultiEncoder/elevation[channel] <float>
        """
        parts = [p for p in address.split("/") if p]
        if not parts:
            return

        # Pattern: /MultiEncoder/<id>/azimuth or elevation
        if len(parts) >= 3 and parts[-1].lower() in ["azimuth", "elevation"]:
            param_name = parts[-1].lower()
            try:
                channel_id = int(parts[-2])
                source = self.state_manager.get_or_create_source(channel_id)
                value = float(args[0])

                if param_name == "azimuth":
                    source.update_position(azimuth=value)
                else:
                    source.update_position(elevation=value)
                return
            except ValueError:
                pass

        # Pattern: /MultiEncoder/azimuth0 or /MultiEncoder/elevation0
        last_part = parts[-1].lower()
        for prefix, param in [("azimuth", "azimuth"), ("elevation", "elevation")]:
            if not last_part.startswith(prefix):
                continue

            num_str = last_part[len(prefix):]
            if not num_str.isdigit():
                continue

            channel_id = int(num_str) + 1  # 0-indexed to 1-indexed
            source = self.state_manager.get_or_create_source(channel_id)
            value = float(args[0])

            if param == "azimuth":
                source.update_position(azimuth=value)
            else:
                source.update_position(elevation=value)
            return


# =====================================================================
# 5. UI & VISUAL RENDERER
# =====================================================================

class ProjectionCanvasView:
    """
    Renders visual markers on a Tkinter canvas representing either a
    single projector screen or a multi-screen preview layout.
    """

    def __init__(self, root: tk.Tk, title: str, width: int, height: int, is_preview: bool):
        self.root = root
        self.title = title
        self.width = width
        self.height = height
        self.is_preview = is_preview

        self.canvas = tk.Canvas(root, width=width, height=height, bg="#0A0A0E", highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)

    def clear(self) -> None:
        """Clears previous frame elements."""
        self.canvas.delete("all")

    def draw_projector_frame(
        self,
        proj_id: ProjectorId,
        x_offset: float,
        y_offset: float,
        scale: float
    ) -> None:
        """Draws screen borders and labels for preview mode."""
        w = PROJECTOR_WIDTH * scale
        h = PROJECTOR_HEIGHT * scale

        # Border outline
        self.canvas.create_rectangle(
            x_offset, y_offset, x_offset + w, y_offset + h,
            outline="#333344", width=2
        )

        # Center wall seam dividing line
        self.canvas.create_line(
            x_offset + w / 2.0, y_offset,
            x_offset + w / 2.0, y_offset + h,
            fill="#222233", dash=(4, 4)
        )

        # Title badge
        label = f"PROJECTOR {proj_id.value.upper()}"
        self.canvas.create_text(
            x_offset + 14, y_offset + 18,
            text=label, fill="#8888AA", anchor="w",
            font=("Helvetica", 10, "bold")
        )

    def draw_source_spot(
        self,
        pixel_x: float,
        pixel_y: float,
        color_hex: str,
        channel_id: int,
        alpha: float,
        scale: float = 1.0,
        x_offset: float = 0.0,
        y_offset: float = 0.0
    ) -> None:
        """Draws a multi-layered glowing spotlight marker."""
        center_x = x_offset + pixel_x * scale
        center_y = y_offset + pixel_y * scale

        # Spotlight outer halo
        halo_radius = 48.0 * scale
        self.canvas.create_oval(
            center_x - halo_radius, center_y - halo_radius,
            center_x + halo_radius, center_y + halo_radius,
            fill="", outline=color_hex, width=1
        )

        # Middle glowing circle
        mid_radius = 24.0 * scale
        self.canvas.create_oval(
            center_x - mid_radius, center_y - mid_radius,
            center_x + mid_radius, center_y + mid_radius,
            fill="", outline=color_hex, width=2
        )

        # Core glowing bead
        core_radius = 8.0 * scale
        self.canvas.create_oval(
            center_x - core_radius, center_y - core_radius,
            center_x + core_radius, center_y + core_radius,
            fill=color_hex, outline="#FFFFFF", width=1
        )

        # Channel label
        self.canvas.create_text(
            center_x + core_radius + 6, center_y - core_radius - 4,
            text=f"CH {channel_id}", fill="#FFFFFF", anchor="w",
            font=("Helvetica", max(8, int(9 * scale)), "bold")
        )


class AmbisonicsOverlayApp:
    """
    Main application orchestrating the OSC listener, room geometry mapping,
    and multi-projector rendering.
    """

    def __init__(
        self,
        display_mode: DisplayMode = DisplayMode.COMPOSITE_PREVIEW,
        osc_port: int = DEFAULT_OSC_PORT,
        calibration_path: str = "mapping_floor.json"
    ):
        self.display_mode = display_mode
        self.osc_port = osc_port
        self.calibration_path = calibration_path

        self.state_manager = SourceStateManager()
        self.calibration_data = self._load_calibration()
        self.geometry_engine = RoomGeometryEngine(self.calibration_data)

        self.root = tk.Tk()
        self.root.title("Ambisonics IEM Projector Overlay")
        self.root.configure(bg="#0A0A0E")

        self.preview_scale = 0.45
        self.window_width = int(PROJECTOR_WIDTH * 2 * self.preview_scale + 40)
        self.window_height = int(PROJECTOR_HEIGHT * 2 * self.preview_scale + 70)
        self.root.geometry(f"{self.window_width}x{self.window_height}")

        self.canvas_view = ProjectionCanvasView(
            self.root, "Preview", self.window_width, self.window_height, is_preview=True
        )

        # Start OSC listener
        self.osc_listener = IemOscListener(DEFAULT_OSC_BIND_IP, self.osc_port, self.state_manager)
        self.osc_listener.start()

        # Handle window closure
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Initial default source so something is visible immediately
        self.state_manager.get_or_create_source(1)

        # Schedule animation loop
        self.root.after(UI_REFRESH_INTERVAL_MS, self.render_loop)

    def _load_calibration(self) -> Dict:
        """Loads calibration mapping JSON from disk, falling back gracefully."""
        candidate_paths = [self.calibration_path, "mapping_floor.json", "mapping.json"]

        for path in candidate_paths:
            if not os.path.exists(path):
                continue
            try:
                with open(path, "r") as f:
                    data = json.load(f)
                    print(f"[Calibration] Successfully loaded '{path}'")
                    return data
            except Exception as err:
                print(f"[Calibration] Notice: Could not read '{path}': {err}")

        print("[Calibration] Using standard geometric quad defaults.")
        return {}

    def render_loop(self) -> None:
        """Refreshes the canvas with all active audio source footprints."""
        self.canvas_view.clear()

        # Layout for 4 projectors in 2x2 grid
        grid_layout = [
            (ProjectorId.PROJ_1E2, 10, 10),
            (ProjectorId.PROJ_3E4, 20 + PROJECTOR_WIDTH * self.preview_scale, 10),
            (ProjectorId.PROJ_5E6, 10, 20 + PROJECTOR_HEIGHT * self.preview_scale),
            (ProjectorId.PROJ_7E8, 20 + PROJECTOR_WIDTH * self.preview_scale, 20 + PROJECTOR_HEIGHT * self.preview_scale),
        ]

        # Draw projector frames
        for proj_id, x_off, y_off in grid_layout:
            self.canvas_view.draw_projector_frame(proj_id, x_off, y_off, self.preview_scale)

        # Retrieve active audio sources
        sources = self.state_manager.get_all_active_sources()
        proj_offsets = {p: (x, y) for p, x, y in grid_layout}

        # Render each source
        for source in sources:
            azimuth, elevation, _ = source.get_coordinates()
            footprints = self.geometry_engine.map_ambisonic_direction(azimuth, elevation)

            for fp in footprints:
                if fp.projector_id not in proj_offsets:
                    continue

                x_off, y_off = proj_offsets[fp.projector_id]
                self.canvas_view.draw_source_spot(
                    pixel_x=fp.pixel_x,
                    pixel_y=fp.pixel_y,
                    color_hex=source.color_hex,
                    channel_id=source.channel_id,
                    alpha=fp.alpha_intensity,
                    scale=self.preview_scale,
                    x_offset=x_off,
                    y_offset=y_off
                )

        # Header status line
        source_count = len(sources)
        status_text = f"OSC Listening: Port {self.osc_port} | Active Sources: {source_count}"
        self.canvas_view.canvas.create_text(
            15, self.window_height - 15,
            text=status_text, fill="#666688", anchor="w",
            font=("Helvetica", 9)
        )

        self.root.after(UI_REFRESH_INTERVAL_MS, self.render_loop)

    def run(self) -> None:
        """Runs the GUI event loop."""
        self.root.mainloop()

    def on_close(self) -> None:
        """Performs cleanup upon window closing."""
        print("Shutting down Ambisonics Projector Bridge...")
        self.osc_listener.stop()
        self.root.destroy()


# =====================================================================
# 6. ENTRY POINT
# =====================================================================

def main() -> None:
    """CLI Entry point."""
    port = DEFAULT_OSC_PORT
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])

    app = AmbisonicsOverlayApp(osc_port=port)
    app.run()


if __name__ == "__main__":
    main()
