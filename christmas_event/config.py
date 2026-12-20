"""Configuration constants, enums, sound-object definitions, and presets."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Dict, Tuple


BASE_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = BASE_DIR.parent
CALIBRATION_FILE_PATH = (
    BASE_DIR / "calibration_tuned.json"
    if (BASE_DIR / "calibration_tuned.json").exists()
    else (
        WORKSPACE_ROOT / "calibration_tuned.json"
        if (WORKSPACE_ROOT / "calibration_tuned.json").exists()
        else WORKSPACE_ROOT / "calibration_merged.json"
    )
)
WEB_ROOT = BASE_DIR / "web"
AUDIO_ROOT = BASE_DIR / "audio"
STEMS_UPLOAD_DIR = AUDIO_ROOT / "stems"
BEDS_UPLOAD_DIR = AUDIO_ROOT / "beds"
AUDIO_PREVIEW_CACHE_DIR = AUDIO_ROOT / "previews"
CUSTOM_ICONS_DIR = BASE_DIR / "custom_icons"
LAYOUTS_DIR = BASE_DIR / "layouts"
DEFAULT_ALLRA_LAYOUT_PATH = LAYOUTS_DIR / "RCF-all-3-rings-decoder.json"
VIDEO_CACHE_DIR = BASE_DIR / "video_cache"
BIDULE_GENERATED_DIR = BASE_DIR / "bidule_generated"


class ProjectorId(Enum):
    """Identifier for the four dual-wall + floor projector outputs."""

    PROJ_1E2 = "1e2"
    PROJ_3E4 = "3e4"
    PROJ_5E6 = "5e6"
    PROJ_7E8 = "7e8"


class OscFormat(Enum):
    """Supported IEM MultiEncoder OSC address conventions."""

    IEM_FLAT_ZERO_INDEXED = "iem_flat"
    SLASH_ONE_INDEXED = "slash_indexed"
    BOTH = "both"


class SoundObjectKind(Enum):
    """Semantic kind determining procedural visuals for each sound object."""

    SLEIGH_BELLS = "sleigh_bells"
    FIREPLACE = "fireplace"
    CHURCH_CARILLON = "church_carillon"
    MUSIC_BOX = "music_box"
    WINTER_WIND = "winter_wind"
    CHOIR_PAD = "choir_pad"
    ORB = "orb"
    DIAMOND = "diamond"
    WAVE = "wave"
    SUNBURST = "sunburst"


class VisualTheme(Enum):
    """Selectable real-time WebGL2 graphical themes across all 8 walls and floor."""

    CHRISTMAS_EVE = "christmas_eve"
    COSMIC_NEBULA = "cosmic_nebula"
    FOREST_FIREFLIES = "forest_fireflies"
    OCEAN_ABYSS = "ocean_abyss"
    NEON_HORIZON = "neon_horizon"
    MINIMAL_STUDIO = "minimal_studio"


class AudioAssetRole(Enum):
    """Distinguishes mono spatialized object stems from background soundbeds."""

    MONO_STEM = "stem"
    SOUNDBED = "soundbed"


class LaunchMode(Enum):
    """Startup presentation mode for the real-time server."""

    PREVIEW = "preview"
    PROJECTORS_KIOSK = "projectors"
    HEADLESS = "headless"


class MuteState(Enum):
    """Audio mute state for a sound object."""

    ACTIVE = "active"
    MUTED = "muted"


class OrbitMode(Enum):
    """Motion state for a sound object."""

    MANUAL = "manual"
    AUTO_ORBIT = "auto_orbit"


class AzimuthDirection(Enum):
    """Maps controller/IEM azimuth sign to room projection yaw direction."""

    STANDARD_IEM = "standard_iem"
    INVERTED = "inverted"


class BlackoutMode(Enum):
    """Master projection visibility state."""

    LIVE = "live"
    BLACKOUT = "blackout"


class PlaybackMode(Enum):
    """Active visual playback source for the 4-projector WebGL2 renderer."""

    INTERACTIVE_CHRISTMAS = "christmas"
    VIDEO_360 = "video_360"


class StereoLayout(Enum):
    """Equirectangular frame packing for 360-degree video sources."""

    MONO = "mono"
    TOP_BOTTOM = "top_bottom"
    SIDE_BY_SIDE = "side_by_side"


class VideoPrepStatus(Enum):
    """Lifecycle status for probing, extracting, and preparing a 360 video."""

    IDLE = "idle"
    PREPARING = "preparing"
    READY = "ready"
    ERROR = "error"


class AudioDevicePreset(Enum):
    """Target audio output device wired after AllRADecoder in generated .bidule."""

    MADIFACE_XT = "madiface_xt"
    DEFAULT_OUTPUT = "default_output"
    CUSTOM = "custom"
    UNCONNECTED = "unconnected"


class AllraPluginFormat(Enum):
    """Plugin format used for IEM AllRADecoder inside generated .bidule files."""

    VST3 = "vst3"
    VST2 = "vst2"


class AllraWeights(Enum):
    """Decoder weighting preset supported by IEM AllRADecoder."""

    BASIC = "basic"
    MAX_RE = "maxrE"
    IN_PHASE = "inPhase"


class BiduleTransportAction(Enum):
    """Transport commands sent over OSC to Plogue Bidule Audio File Player."""

    PLAY = "play"
    PAUSE = "pause"
    STOP = "stop"
    RESTART = "restart"
    SEEK = "seek"


class LoopMode(Enum):
    """Playback repeat mode for 360 video and Bidule audio file playback."""

    ONCE = "once"
    LOOP = "loop"


# Network and OSC port defaults
DEFAULT_HTTP_PORT = 8090
DEFAULT_WS_PORT = 8091
DEFAULT_OSC_TARGET_IP = "127.0.0.1"
DEFAULT_OSC_OUT_PORT = 9002
DEFAULT_OSC_IN_PORT = 9003
DEFAULT_BIDULE_OSC_PORT = 8000

# Plogue Bidule and AllRADecoder generation defaults
BIDULE_VIDEO_PLAYER_NAME = "Audio_File_Player_Video"
MADIFACE_DEVICE_NAME = "MADIface XT (23804607)(duplex)"
MADIFACE_DEVICE_TYPE = "AudioDuplex_2"
MADIFACE_IN_CHANNELS = 198
MADIFACE_OUT_CHANNELS = 196
DEFAULT_AUDIO_OUTPUT_NAME = "Default Audio Output"
DEFAULT_AUDIO_OUTPUT_TYPE = "AudioOutput_0"
CUSTOM_AUDIO_OUTPUT_TYPE = "AudioOutput_1"
ALLRA_VST3_TYPE = "{ABCDEF01-9182-FAEB-4945-4D41416C5261}"
ALLRA_VST2_TYPE = "1097618017"
ALLRA_DISPLAY_NAME = "AllRADecoder default ins default outs_0"

# Video and audio preparation defaults
SUPPORTED_VIDEO_EXTENSIONS: Tuple[str, ...] = (".mp4", ".mov", ".mkv", ".webm")
SUPPORTED_AUDIO_EXTENSIONS: Tuple[str, ...] = (".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aif", ".aiff")
SUPPORTED_ICON_EXTENSIONS: Tuple[str, ...] = (".png", ".svg", ".jpg", ".jpeg", ".webp")
VIDEO_MAX_WEB_WIDTH = 4096

# Live soundscape object/soundbed limits and Bidule plugin identifiers
MAX_SOUND_OBJECTS = 8
MAX_SOUNDBEDS = 2
MAX_ICON_UPLOAD_BYTES = 5 * 1024 * 1024
MULTIENCODER_VST3_TYPE = "{ABCDEF01-9182-FAEB-4945-4D414D75456E}"
MULTIENCODER_DISPLAY_NAME = "MultiEncoder default ins default outs_0"
SCENEROTATOR_VST3_TYPE = "{ABCDEF01-9182-FAEB-4945-4D415363526F}"
SCENEROTATOR_DISPLAY_NAME = "SceneRotator default ins default outs_0"
DEFAULT_BED_ROTATOR_BASE_PORT = 9004
BIDULE_MAX_LINEAR_GAIN = 3.16228
EXTRA_OBJECT_COLORS: Tuple[str, ...] = ("#F77F00", "#80ED99")
EXTRA_OBJECT_KINDS: Tuple[SoundObjectKind, ...] = (SoundObjectKind.ORB, SoundObjectKind.SUNBURST)

ICON_LABELS: Dict[SoundObjectKind, str] = {
    SoundObjectKind.SLEIGH_BELLS: "Sleigh Bells",
    SoundObjectKind.FIREPLACE: "Fireplace Flame",
    SoundObjectKind.CHURCH_CARILLON: "Carillon Chime",
    SoundObjectKind.MUSIC_BOX: "Snowflake Star",
    SoundObjectKind.WINTER_WIND: "Swirling Wind",
    SoundObjectKind.CHOIR_PAD: "Halo Aura",
    SoundObjectKind.ORB: "Glowing Orb",
    SoundObjectKind.DIAMOND: "Crystal Diamond",
    SoundObjectKind.WAVE: "Acoustic Wave",
    SoundObjectKind.SUNBURST: "Radial Sunburst",
}

THEME_PRESETS: Dict[str, Dict] = {
    VisualTheme.CHRISTMAS_EVE.value: {
        "label": "Christmas Winter Eve",
        "primary_color": "#14D18C",
        "secondary_color": "#6147E0",
        "bg_tint": "#0F2447",
        "default_particles": 0.78,
        "default_atmosphere": 0.72,
        "particles_label": "Snow Intensity",
        "atmosphere_label": "Aurora Intensity",
    },
    VisualTheme.COSMIC_NEBULA.value: {
        "label": "Cosmic Nebula",
        "primary_color": "#D946EF",
        "secondary_color": "#38BDF8",
        "bg_tint": "#0B0722",
        "default_particles": 0.85,
        "default_atmosphere": 0.82,
        "particles_label": "Starfield Drift",
        "atmosphere_label": "Nebula Glow",
    },
    VisualTheme.FOREST_FIREFLIES.value: {
        "label": "Enchanted Forest",
        "primary_color": "#A3E635",
        "secondary_color": "#10B981",
        "bg_tint": "#061A14",
        "default_particles": 0.70,
        "default_atmosphere": 0.65,
        "particles_label": "Firefly Density",
        "atmosphere_label": "Canopy Mist",
    },
    VisualTheme.OCEAN_ABYSS.value: {
        "label": "Bioluminescent Ocean",
        "primary_color": "#22D3EE",
        "secondary_color": "#3B82F6",
        "bg_tint": "#031628",
        "default_particles": 0.75,
        "default_atmosphere": 0.78,
        "particles_label": "Bubble Drift",
        "atmosphere_label": "Caustics Intensity",
    },
    VisualTheme.NEON_HORIZON.value: {
        "label": "Neon Synth Grid",
        "primary_color": "#FF2E93",
        "secondary_color": "#00F5D4",
        "bg_tint": "#120624",
        "default_particles": 0.55,
        "default_atmosphere": 0.85,
        "particles_label": "Synth Sparks",
        "atmosphere_label": "Grid Glow",
    },
    VisualTheme.MINIMAL_STUDIO.value: {
        "label": "Minimal Dark Studio",
        "primary_color": "#64748B",
        "secondary_color": "#334155",
        "bg_tint": "#080A0F",
        "default_particles": 0.12,
        "default_atmosphere": 0.25,
        "particles_label": "Dust Motes",
        "atmosphere_label": "Horizon Ring",
    },
}


@dataclass(frozen=True)
class SoundbedSpec:
    """Default configuration for one background soundbed slot."""

    bed_id: str
    name: str
    bidule_player_name: str
    bidule_gain_name: str
    rotator_osc_port: int
    initial_gain_db: float


DEFAULT_SOUNDBED_SPECS: Tuple[SoundbedSpec, ...] = (
    SoundbedSpec(
        bed_id="bed_1",
        name="Soundbed 1 (Ambience)",
        bidule_player_name="Audio_File_Player_Bed1",
        bidule_gain_name="Multi_Gain_Bed1",
        rotator_osc_port=DEFAULT_BED_ROTATOR_BASE_PORT,
        initial_gain_db=-3.0,
    ),
    SoundbedSpec(
        bed_id="bed_2",
        name="Soundbed 2 (Pad)",
        bidule_player_name="Audio_File_Player_Bed2",
        bidule_gain_name="Multi_Gain_Bed2",
        rotator_osc_port=DEFAULT_BED_ROTATOR_BASE_PORT + 1,
        initial_gain_db=-6.0,
    ),
)


def bidule_stem_module_name(channel: int) -> str:
    """Return the canonical Bidule Audio File Player name for a mono stem channel."""
    return f"Audio_File_Player_Stem_{int(channel)}"

# Room and optical calibration constants matching projection_mapper_with_floor.py
PROJECTOR_WIDTH = 1920
PROJECTOR_HEIGHT = 1080
ROOM_WALL_COUNT = 8
WALL_SPAN_DEG = 360.0 / ROOM_WALL_COUNT
WALL_HALF_ANGLE_DEG = WALL_SPAN_DEG / 2.0
V_FOV_DEG = 80.0
YAW_OFFSET_DEG = -157.5

WALL_OVERSHOOT = 0.3
FLOOR_FADE_INNER = 0.3
FLOOR_FADE_OUTER = 0.8
FLOOR_EDGE_FADE_DEG = 8.0

# Simulation and audio defaults
SIMULATION_HZ = 60.0
SIMULATION_DT = 1.0 / SIMULATION_HZ
DEFAULT_SNOW_INTENSITY = 0.78
DEFAULT_AURORA_INTENSITY = 0.72
DEFAULT_ROOM_YAW_OFFSET_DEG = 0.0
MIN_GAIN_DB = -48.0
MAX_GAIN_DB = 6.0
MIN_ELEVATION_DEG = -65.0
MAX_ELEVATION_DEG = 55.0

# Audio synthesis defaults
AUDIO_SAMPLE_RATE = 48000
AUDIO_BIT_DEPTH_BITS = 24
AUDIO_CHANNELS_MONO = 1


@dataclass(frozen=True)
class ProjectorCalibrationSpec:
    """Calibration key, physical wall center angles, and macOS display UUID."""

    projector_id: ProjectorId
    calibration_key: str
    left_angle_deg: float
    right_angle_deg: float
    display_uuid: str
    fallback_origin_x: int
    fallback_origin_y: int


PROJECTOR_CONFIGS: Tuple[ProjectorCalibrationSpec, ...] = (
    ProjectorCalibrationSpec(
        projector_id=ProjectorId.PROJ_1E2,
        calibration_key="1e2_20260927.png",
        left_angle_deg=22.5,
        right_angle_deg=67.5,
        display_uuid="210B3308-8B9C-4DEC-9A4C-A059EA5C9081",
        fallback_origin_x=1920,
        fallback_origin_y=0,
    ),
    ProjectorCalibrationSpec(
        projector_id=ProjectorId.PROJ_3E4,
        calibration_key="3e4_20260927_2.png",
        left_angle_deg=112.5,
        right_angle_deg=157.5,
        display_uuid="6C253A64-6F43-4DAB-96E0-EE49B9192DE6",
        fallback_origin_x=3840,
        fallback_origin_y=0,
    ),
    ProjectorCalibrationSpec(
        projector_id=ProjectorId.PROJ_5E6,
        calibration_key="5e6_20260927.png",
        left_angle_deg=202.5,
        right_angle_deg=247.5,
        display_uuid="2AB162DC-DE4B-40DF-BDC0-15CE1AD917E0",
        fallback_origin_x=5760,
        fallback_origin_y=0,
    ),
    ProjectorCalibrationSpec(
        projector_id=ProjectorId.PROJ_7E8,
        calibration_key="7e8_20260927.png",
        left_angle_deg=292.5,
        right_angle_deg=337.5,
        display_uuid="132BAF8F-BB24-4944-861A-227FF84D3187",
        fallback_origin_x=7680,
        fallback_origin_y=0,
    ),
)


@dataclass(frozen=True)
class SoundObjectSpec:
    """Initial parameters for one interactive Christmas sound object."""

    object_id: str
    channel: int
    name: str
    kind: SoundObjectKind
    color_hex: str
    audio_file: str
    initial_azimuth_deg: float
    initial_elevation_deg: float
    initial_gain_db: float
    default_orbit_speed_deg_s: float
    initial_orbit_mode: OrbitMode


DEFAULT_SOUND_OBJECTS: Tuple[SoundObjectSpec, ...] = (
    SoundObjectSpec(
        object_id="sleigh_bells",
        channel=1,
        name="Sleigh Bells",
        kind=SoundObjectKind.SLEIGH_BELLS,
        color_hex="#FFD166",
        audio_file="01_sleigh_bells.wav",
        initial_azimuth_deg=0.0,
        initial_elevation_deg=10.0,
        initial_gain_db=0.0,
        default_orbit_speed_deg_s=14.0,
        initial_orbit_mode=OrbitMode.MANUAL,
    ),
    SoundObjectSpec(
        object_id="fireplace",
        channel=2,
        name="Crackling Fireplace",
        kind=SoundObjectKind.FIREPLACE,
        color_hex="#FF6B35",
        audio_file="02_fireplace.wav",
        initial_azimuth_deg=-60.0,
        initial_elevation_deg=-18.0,
        initial_gain_db=0.0,
        default_orbit_speed_deg_s=6.0,
        initial_orbit_mode=OrbitMode.MANUAL,
    ),
    SoundObjectSpec(
        object_id="church_carillon",
        channel=3,
        name="Church Carillon",
        kind=SoundObjectKind.CHURCH_CARILLON,
        color_hex="#72EFDD",
        audio_file="03_church_carillon.wav",
        initial_azimuth_deg=65.0,
        initial_elevation_deg=22.0,
        initial_gain_db=0.0,
        default_orbit_speed_deg_s=-10.0,
        initial_orbit_mode=OrbitMode.MANUAL,
    ),
    SoundObjectSpec(
        object_id="music_box",
        channel=4,
        name="Music Box",
        kind=SoundObjectKind.MUSIC_BOX,
        color_hex="#FF99C8",
        audio_file="04_music_box.wav",
        initial_azimuth_deg=135.0,
        initial_elevation_deg=5.0,
        initial_gain_db=-2.0,
        default_orbit_speed_deg_s=12.0,
        initial_orbit_mode=OrbitMode.MANUAL,
    ),
    SoundObjectSpec(
        object_id="winter_wind",
        channel=5,
        name="Winter Wind",
        kind=SoundObjectKind.WINTER_WIND,
        color_hex="#48CAE4",
        audio_file="05_winter_wind.wav",
        initial_azimuth_deg=-135.0,
        initial_elevation_deg=18.0,
        initial_gain_db=-3.0,
        default_orbit_speed_deg_s=-16.0,
        initial_orbit_mode=OrbitMode.AUTO_ORBIT,
    ),
    SoundObjectSpec(
        object_id="choir_pad",
        channel=6,
        name="Angelic Choir Pad",
        kind=SoundObjectKind.CHOIR_PAD,
        color_hex="#C77DFF",
        audio_file="06_choir_pad.wav",
        initial_azimuth_deg=180.0,
        initial_elevation_deg=14.0,
        initial_gain_db=-1.0,
        default_orbit_speed_deg_s=8.0,
        initial_orbit_mode=OrbitMode.MANUAL,
    ),
)


# OSC module name (spaces -> underscores) of each Plogue Bidule Audio File Player.
BIDULE_PLAYER_MODULE_BY_OBJECT: Dict[str, str] = {
    "sleigh_bells": "Audio_File_Player_Bells",
    "fireplace": "Audio_File_Player_Fireplace",
    "church_carillon": "Audio_File_Player_Carillon",
    "music_box": "Audio_File_Player_Music_Box",
    "winter_wind": "Audio_File_Player_Wind",
    "choir_pad": "Audio_File_Player_Choir",
}


SCENE_PRESETS: Dict[str, Dict] = {
    "starry_eve": {
        "label": "Starry Christmas Eve",
        "snow_intensity": 0.78,
        "aurora_intensity": 0.72,
        "objects": {
            "sleigh_bells": {"azimuth": 0.0, "elevation": 10.0, "gain_db": 0.0, "muted": False, "auto_orbit": False},
            "fireplace": {"azimuth": -60.0, "elevation": -18.0, "gain_db": 0.0, "muted": False, "auto_orbit": False},
            "church_carillon": {"azimuth": 65.0, "elevation": 22.0, "gain_db": 0.0, "muted": False, "auto_orbit": False},
            "music_box": {"azimuth": 135.0, "elevation": 5.0, "gain_db": -2.0, "muted": False, "auto_orbit": False},
            "winter_wind": {"azimuth": -135.0, "elevation": 18.0, "gain_db": -3.0, "muted": False, "auto_orbit": True},
            "choir_pad": {"azimuth": 180.0, "elevation": 14.0, "gain_db": -1.0, "muted": False, "auto_orbit": False},
        },
    },
    "cozy_fireplace": {
        "label": "Cozy Fireplace Circle",
        "snow_intensity": 0.45,
        "aurora_intensity": 0.35,
        "objects": {
            "sleigh_bells": {"azimuth": 110.0, "elevation": 16.0, "gain_db": -8.0, "muted": False, "auto_orbit": False},
            "fireplace": {"azimuth": 0.0, "elevation": -28.0, "gain_db": 2.0, "muted": False, "auto_orbit": False},
            "church_carillon": {"azimuth": -115.0, "elevation": 24.0, "gain_db": -10.0, "muted": False, "auto_orbit": False},
            "music_box": {"azimuth": 42.0, "elevation": -6.0, "gain_db": 0.0, "muted": False, "auto_orbit": False},
            "winter_wind": {"azimuth": 180.0, "elevation": 28.0, "gain_db": -8.0, "muted": False, "auto_orbit": False},
            "choir_pad": {"azimuth": -50.0, "elevation": 12.0, "gain_db": -4.0, "muted": False, "auto_orbit": False},
        },
    },
    "winter_orbit": {
        "label": "Winter Wonderland Orbit",
        "snow_intensity": 1.0,
        "aurora_intensity": 0.95,
        "objects": {
            "sleigh_bells": {"azimuth": 0.0, "elevation": 14.0, "gain_db": 1.0, "muted": False, "auto_orbit": True},
            "fireplace": {"azimuth": -90.0, "elevation": -20.0, "gain_db": -4.0, "muted": False, "auto_orbit": False},
            "church_carillon": {"azimuth": 90.0, "elevation": 20.0, "gain_db": 0.0, "muted": False, "auto_orbit": True},
            "music_box": {"azimuth": 150.0, "elevation": 6.0, "gain_db": -2.0, "muted": False, "auto_orbit": True},
            "winter_wind": {"azimuth": -150.0, "elevation": 22.0, "gain_db": 0.0, "muted": False, "auto_orbit": True},
            "choir_pad": {"azimuth": 180.0, "elevation": 18.0, "gain_db": 0.0, "muted": False, "auto_orbit": True},
        },
    },
    "cathedral_bells": {
        "label": "Cathedral Bells",
        "snow_intensity": 0.55,
        "aurora_intensity": 0.85,
        "objects": {
            "sleigh_bells": {"azimuth": -45.0, "elevation": 18.0, "gain_db": -9.0, "muted": False, "auto_orbit": False},
            "fireplace": {"azimuth": 180.0, "elevation": -24.0, "gain_db": -12.0, "muted": True, "auto_orbit": False},
            "church_carillon": {"azimuth": 0.0, "elevation": 28.0, "gain_db": 2.0, "muted": False, "auto_orbit": False},
            "music_box": {"azimuth": 70.0, "elevation": 8.0, "gain_db": -6.0, "muted": False, "auto_orbit": False},
            "winter_wind": {"azimuth": -120.0, "elevation": 20.0, "gain_db": -4.0, "muted": False, "auto_orbit": True},
            "choir_pad": {"azimuth": 180.0, "elevation": 22.0, "gain_db": 2.0, "muted": False, "auto_orbit": False},
        },
    },
}
