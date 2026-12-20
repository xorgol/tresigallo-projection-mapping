"""Zero-dependency Plogue Bidule (.bidule) XML and IEM AllRADecoder generator."""

import base64
from dataclasses import dataclass
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
from typing import Dict, List, Optional, Sequence, Tuple
import xml.etree.ElementTree as ET
import zlib

from config import (
    ALLRA_DISPLAY_NAME,
    ALLRA_VST2_TYPE,
    ALLRA_VST3_TYPE,
    AllraPluginFormat,
    AllraWeights,
    AudioDevicePreset,
    BIDULE_MAX_LINEAR_GAIN,
    BIDULE_VIDEO_PLAYER_NAME,
    CUSTOM_AUDIO_OUTPUT_TYPE,
    DEFAULT_ALLRA_LAYOUT_PATH,
    DEFAULT_AUDIO_OUTPUT_NAME,
    DEFAULT_AUDIO_OUTPUT_TYPE,
    LAYOUTS_DIR,
    LoopMode,
    MADIFACE_DEVICE_NAME,
    MADIFACE_DEVICE_TYPE,
    MADIFACE_IN_CHANNELS,
    MADIFACE_OUT_CHANNELS,
    MULTIENCODER_DISPLAY_NAME,
    MULTIENCODER_VST3_TYPE,
    SCENEROTATOR_DISPLAY_NAME,
    SCENEROTATOR_VST3_TYPE,
)


# Binary chunk framing verified against ambix_player.bidule and decoder.bidule
VC2_MAGIC = b"VC2!"
VST2_XML_TERMINATOR = b"\x00"
VST3_JUCE_TRAILER = bytes.fromhex(
    "0000000000000000004a5543455072697661746544617461"
    "00010142797061737300010103001d00000000000000"
    "4a5543455072697661746544617461"
)

# Valid Bidule AudioFileInput_N channel counts
VALID_PLAYER_CHANNEL_COUNTS: Tuple[int, ...] = (1, 2, 4, 8, 16, 32, 64)
MIN_ALLRA_ORDER = 1
MAX_ALLRA_ORDER = 7
DEFAULT_ALLRA_ORDER = 2
ALLRA_IO_CHANNELS = 64
MIN_OUTPUT_DEVICE_CHANNELS = 2

# Stable Bidule module IDs for generated patches
ROOT_GROUP_UID = "UID_1026570522"
PLAYER_MODULE_UID = "UID_2000000001"
ALLRA_MODULE_UID = "UID_2000000002"
OUTPUT_DEVICE_UID = "UID_2000000003"
MULTIENCODER_MODULE_UID = "UID_3000000100"
STEM_UID_BASE = 3000000001
BED_PLAYER_UID_BASE = 3000000200
BED_GAIN_UID_BASE = 3000000300
BED_ROTATOR_UID_BASE = 3000000400
DEFAULT_SOUNDSCAPE_AMBI_ORDER = 3

# Bidule XML header and schema metadata
BIDULE_XML_DECLARATION = '<?xml version="1.0" encoding="ISO-8859-1"?>\n'
BIDULE_XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
BIDULE_XSD_NAME = "Bidule.xsd"
BIDULE_SCALE_FACTOR = "2"

# VST3 parameter IDs extracted from ambix_player.bidule
VST3_PARAM_EXPORT_DECODER = "478633456"
VST3_PARAM_DECODER_ORDER = "999552362"
VST3_PARAM_USE_SN3D = "1072718846"
VST3_PARAM_WEIGHTS = "1230441723"
VST3_PARAM_INPUT_ORDER = "1430992908"
VST3_PARAM_BYPASS = "1652125811"
VST3_PARAM_AUX = "1886548852"
VST3_PARAM_EXPORT_LAYOUT = "1999409171"

# VST2 parameter IDs extracted from decoder.bidule
VST2_PARAM_INPUT_ORDER = "0"
VST2_PARAM_USE_SN3D = "1"
VST2_PARAM_DECODER_ORDER = "2"
VST2_PARAM_EXPORT_DECODER = "3"
VST2_PARAM_EXPORT_LAYOUT = "4"
VST2_PARAM_WEIGHTS = "5"

WEIGHTS_TO_XML_VALUE: Dict[AllraWeights, str] = {
    AllraWeights.BASIC: "0.0",
    AllraWeights.MAX_RE: "1.0",
    AllraWeights.IN_PHASE: "2.0",
}

WEIGHTS_TO_NORM_VALUE: Dict[AllraWeights, str] = {
    AllraWeights.BASIC: "0.0",
    AllraWeights.MAX_RE: "0.500000",
    AllraWeights.IN_PHASE: "1.000000",
}

WEIGHTS_NAME_MAP: Dict[str, AllraWeights] = {
    "basic": AllraWeights.BASIC,
    "maxre": AllraWeights.MAX_RE,
    "inphase": AllraWeights.IN_PHASE,
}

# Standard Bidule meta parameter defaults
BIDULE_PARAM_ENABLED = "-9"
BIDULE_PARAM_BYPASS_META = "-7"
BIDULE_PARAM_LOCK = "-5"
BIDULE_PARAM_PROC_MODE = "-2"


@dataclass(frozen=True)
class LoudspeakerSpec:
    """Single loudspeaker entry from an IEM AllRADecoder layout JSON."""

    azimuth: float
    elevation: float
    radius: float
    channel: int
    is_imaginary: bool
    gain: float


@dataclass(frozen=True)
class AllraLayoutInfo:
    """Parsed metadata and loudspeaker geometry for an AllRADecoder layout."""

    path: Path
    filename: str
    name: str
    description: str
    decoder_order: int
    weights: AllraWeights
    loudspeakers: Tuple[LoudspeakerSpec, ...]
    real_channels: Tuple[int, ...]
    max_channel: int

    def to_summary_dict(self) -> Dict[str, object]:
        """Serialize layout metadata for HTTP API responses."""
        return {
            "filename": self.filename,
            "path": str(self.path),
            "name": self.name,
            "description": self.description,
            "decoder_order": self.decoder_order,
            "weights": self.weights.value,
            "total_speakers": len(self.loudspeakers),
            "real_speakers": len(self.real_channels),
            "max_channel": self.max_channel,
        }


def _infer_order_from_decoder(decoder_dict: Dict) -> int:
    """Infer Ambisonic order from Decoder.Matrix column count when available."""
    matrix = decoder_dict.get("Matrix")
    if not isinstance(matrix, list) or not matrix:
        return DEFAULT_ALLRA_ORDER

    first_row = matrix[0]
    if not isinstance(first_row, list) or not first_row:
        return DEFAULT_ALLRA_ORDER

    col_count = len(first_row)
    order = round(math.sqrt(col_count)) - 1
    return max(MIN_ALLRA_ORDER, min(MAX_ALLRA_ORDER, order))


def _parse_weights(decoder_dict: Dict) -> AllraWeights:
    """Map Decoder.Weights string to AllraWeights enum."""
    raw = str(decoder_dict.get("Weights", AllraWeights.MAX_RE.value)).strip().lower()
    return WEIGHTS_NAME_MAP.get(raw, AllraWeights.MAX_RE)


def parse_allra_layout(layout_path: Path) -> AllraLayoutInfo:
    """Parse an IEM AllRADecoder loudspeaker layout JSON file."""
    if not layout_path.exists():
        raise FileNotFoundError(f"AllRADecoder layout JSON not found: {layout_path}")

    with layout_path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)

    if not isinstance(raw, dict):
        raise ValueError(f"Layout JSON must be an object: {layout_path}")

    layout_block = raw.get("LoudspeakerLayout")
    if not isinstance(layout_block, dict):
        raise ValueError(f"Missing 'LoudspeakerLayout' section in {layout_path}")

    raw_speakers = layout_block.get("Loudspeakers")
    if not isinstance(raw_speakers, list) or not raw_speakers:
        raise ValueError(f"Missing or empty 'Loudspeakers' list in {layout_path}")

    speakers: List[LoudspeakerSpec] = []
    for entry in raw_speakers:
        if not isinstance(entry, dict):
            continue
        speakers.append(
            LoudspeakerSpec(
                azimuth=float(entry.get("Azimuth", 0.0)),
                elevation=float(entry.get("Elevation", 0.0)),
                radius=float(entry.get("Radius", 1.0)),
                channel=int(entry.get("Channel", 1)),
                is_imaginary=bool(entry.get("IsImaginary", False)),
                gain=float(entry.get("Gain", 1.0)),
            )
        )

    if not speakers:
        raise ValueError(f"No valid loudspeaker entries in {layout_path}")

    decoder_dict = raw.get("Decoder") if isinstance(raw.get("Decoder"), dict) else {}
    real_channels = tuple(sorted(sp.channel for sp in speakers if not sp.is_imaginary))
    max_channel = max(real_channels) if real_channels else MIN_OUTPUT_DEVICE_CHANNELS

    return AllraLayoutInfo(
        path=layout_path.resolve(),
        filename=layout_path.name,
        name=str(raw.get("Name", layout_path.stem)),
        description=str(raw.get("Description", "")),
        decoder_order=_infer_order_from_decoder(decoder_dict),
        weights=_parse_weights(decoder_dict),
        loudspeakers=tuple(speakers),
        real_channels=real_channels,
        max_channel=max_channel,
    )


def discover_allra_layouts(
    extra_dirs: Sequence[Path] = (),
) -> List[AllraLayoutInfo]:
    """Discover valid AllRADecoder layout JSONs across layouts and extra folders."""
    search_dirs: List[Path] = [LAYOUTS_DIR, *extra_dirs]
    found_by_name: Dict[str, Tuple[int, float, AllraLayoutInfo]] = {}

    for dir_idx, directory in enumerate(search_dirs):
        try:
            if not directory.exists() or not directory.is_dir():
                continue
            candidates = list(directory.glob("*.json"))
        except (PermissionError, OSError):
            continue

        for candidate in candidates:
            if candidate.name.startswith("._"):
                continue
            try:
                info = parse_allra_layout(candidate)
                mtime = candidate.stat().st_mtime
            except (ValueError, KeyError, TypeError, json.JSONDecodeError, OSError):
                continue

            existing = found_by_name.get(info.filename)
            if existing is None:
                found_by_name[info.filename] = (dir_idx, mtime, info)
                continue

            prev_dir_idx, prev_mtime, _ = existing
            # Prefer bundled layouts directory on equal name, otherwise newest mtime.
            if dir_idx == 0 and prev_dir_idx != 0:
                found_by_name[info.filename] = (dir_idx, mtime, info)
            elif dir_idx != 0 and prev_dir_idx != 0 and mtime > prev_mtime:
                found_by_name[info.filename] = (dir_idx, mtime, info)

    default_name = DEFAULT_ALLRA_LAYOUT_PATH.name
    ordered = sorted(
        found_by_name.values(),
        key=lambda item: (0 if item[2].filename == default_name else 1, -item[1]),
    )
    return [item[2] for item in ordered]


def select_player_channel_count(audio_channels: int) -> int:
    """Return the smallest valid Bidule AudioFileInput channel count >= audio_channels."""
    needed = max(1, int(audio_channels))
    for count in VALID_PLAYER_CHANNEL_COUNTS:
        if count >= needed:
            return count
    return VALID_PLAYER_CHANNEL_COUNTS[-1]


def build_allra_xml(
    layout: AllraLayoutInfo,
    decoder_order: int,
    weights: AllraWeights,
) -> bytes:
    """Build the exact JUCE XML state consumed by IEM AllRADecoder."""
    clamped_order = max(MIN_ALLRA_ORDER, min(MAX_ALLRA_ORDER, int(decoder_order)))
    order_xml_val = float(clamped_order - 1)
    weights_xml_val = WEIGHTS_TO_XML_VALUE[weights]

    root = ET.Element("AllRADecoder")
    params = (
        ("decoderOrder", f"{order_xml_val}"),
        ("exportDecoder", "1.0"),
        ("exportLayout", "1.0"),
        ("inputOrderSetting", "0.0"),
        ("useSN3D", "1.0"),
        ("weights", weights_xml_val),
    )
    for param_id, value in params:
        ET.SubElement(root, "PARAM", {"id": param_id, "value": value})

    ls_parent = ET.SubElement(root, "Loudspeakers")
    for sp in layout.loudspeakers:
        ET.SubElement(
            ls_parent,
            "Element",
            {
                "Azimuth": repr(sp.azimuth),
                "Elevation": repr(sp.elevation),
                "Radius": repr(sp.radius),
                "Channel": str(sp.channel),
                "Imaginary": "1" if sp.is_imaginary else "0",
                "Gain": repr(sp.gain),
            },
        )

    ET.SubElement(
        root,
        "OSCConfig",
        {
            "ReceiverPort": "-1",
            "SenderIP": "",
            "SenderPort": "-1",
            "SenderOSCAddress": "/AllRADecoder/",
            "SenderInterval": "100",
        },
    )

    body = ET.tostring(root, encoding="unicode")
    xml_str = f'<?xml version="1.0" encoding="UTF-8"?> {body}'
    return xml_str.encode("utf-8")


def encode_bidule_chunk(raw_bytes: bytes) -> Tuple[str, int, int]:
    """Compress raw plugin state bytes and compute Bidule's signed-byte checksum."""
    compressed = zlib.compress(raw_bytes)
    checksum = sum(struct.unpack(f"{len(compressed)}b", compressed))
    encoded_b64 = base64.b64encode(compressed).decode("ascii")
    return encoded_b64, len(raw_bytes), checksum


def build_allra_vst3_state(
    layout: AllraLayoutInfo,
    decoder_order: int,
    weights: AllraWeights,
) -> Tuple[str, int, int]:
    """Build encoded VST3ComponentState (VC2! header + XML + JUCEPrivateData trailer)."""
    xml_bytes = build_allra_xml(layout, decoder_order, weights)
    raw = VC2_MAGIC + struct.pack("<I", len(xml_bytes)) + xml_bytes + VST3_JUCE_TRAILER
    return encode_bidule_chunk(raw)


def build_allra_vst2_chunk(
    layout: AllraLayoutInfo,
    decoder_order: int,
    weights: AllraWeights,
) -> Tuple[str, int, int]:
    """Build encoded VST2 VSTChunk (VC2! header + XML + NUL terminator)."""
    xml_bytes = build_allra_xml(layout, decoder_order, weights)
    raw = VC2_MAGIC + struct.pack("<I", len(xml_bytes)) + xml_bytes + VST2_XML_TERMINATOR
    return encode_bidule_chunk(raw)


def _add_param(
    parent: ET.Element,
    param_id: str,
    value: str,
    user_min: str = "0",
    user_max: str = "1",
    locked: str = "false",
    mutation: str = "0.1",
) -> ET.Element:
    elem = ET.SubElement(
        parent,
        "Parameter",
        {
            "id": param_id,
            "userMin": user_min,
            "userMax": user_max,
            "lockedForRandom": locked,
            "mutationFactor": mutation,
        },
    )
    elem.text = value
    return elem


def _add_channel_config(parent: ET.Element, num_in: int, num_out: int) -> None:
    ET.SubElement(
        parent,
        "ChannelConfig",
        {
            "numSampleIn": str(num_in),
            "numSampleOut": str(num_out),
            "numMidiIn": "0",
            "numMidiOut": "0",
            "numFreqIn": "0",
            "numFreqOut": "0",
            "numMagIn": "0",
            "numMagOut": "0",
            "numDiscIn": "0",
            "numDiscOut": "0",
        },
    )


def _add_gui(
    parent: ET.Element,
    x: int,
    y: int,
    w: int,
    h: int,
    generic: bool,
) -> None:
    gui = ET.SubElement(
        parent,
        "Gui",
        {
            "state": "normal",
            "hidden": "false",
            "generic": "true" if generic else "false",
        },
    )
    ET.SubElement(
        gui,
        "Geometry",
        {"x": str(x), "y": str(y), "w": str(w), "h": str(h)},
    )


def _add_standard_meta_params(parent: ET.Element) -> None:
    _add_param(parent, BIDULE_PARAM_ENABLED, "1.0", "0", "0")
    _add_param(parent, BIDULE_PARAM_BYPASS_META, "1", "0", "1")
    _add_param(parent, BIDULE_PARAM_LOCK, "0.0", "0", "0")
    _add_param(parent, BIDULE_PARAM_PROC_MODE, "0.0", "0", "2")


def _add_custom_data(parent: ET.Element, name: str, value: str) -> None:
    elem = ET.SubElement(parent, "CustomData", {"name": name})
    elem.text = value


def _build_player_node(
    group: ET.Element,
    wav_path: Path,
    player_channels: int,
    loop_mode: LoopMode,
) -> None:
    """Append the AudioFileInput_N module pointing at the extracted Ambisonics WAV."""
    player = ET.SubElement(
        group,
        "Bidule",
        {
            "id": PLAYER_MODULE_UID,
            "type": f"com.plogue.AudioFileInput_{player_channels}",
            "displayName": BIDULE_VIDEO_PLAYER_NAME,
            "processingMode": "process",
        },
    )
    ET.SubElement(player, "Geometry", {"x": "-320", "y": "140", "w": "0", "h": "0"})
    _add_channel_config(player, num_in=0, num_out=player_channels)
    _add_gui(player, x=60, y=60, w=320, h=235, generic=True)
    _add_standard_meta_params(player)

    _add_param(player, "0", str(wav_path.resolve()), "0", "0", locked="true", mutation="0")
    _add_param(player, "1", "0", "0", "1")
    _add_param(player, "3", "1" if loop_mode == LoopMode.LOOP else "0", "0", "1")
    _add_param(player, "4", "1.0", "0", "2")


def _build_allra_node(
    group: ET.Element,
    layout: AllraLayoutInfo,
    effective_order: int,
    plugin_format: AllraPluginFormat,
) -> None:
    """Append the IEM AllRADecoder VST3 or VST2 module populated with layout geometry."""
    order_norm = f"{(effective_order - 1) / float(MAX_ALLRA_ORDER - 1):.6f}"
    weights_norm = WEIGHTS_TO_NORM_VALUE[layout.weights]
    is_vst3 = plugin_format == AllraPluginFormat.VST3

    allra = ET.SubElement(
        group,
        "Bidule",
        {
            "id": ALLRA_MODULE_UID,
            "type": ALLRA_VST3_TYPE if is_vst3 else ALLRA_VST2_TYPE,
            "displayName": ALLRA_DISPLAY_NAME,
            "processingMode": "process",
        },
    )
    ET.SubElement(allra, "Geometry", {"x": "0", "y": "0", "w": "0", "h": "0"})
    _add_channel_config(allra, num_in=ALLRA_IO_CHANNELS, num_out=ALLRA_IO_CHANNELS)
    _add_gui(allra, x=400, y=60, w=1000, h=678, generic=False)

    if is_vst3:
        _add_standard_meta_params(allra)
        _add_param(allra, VST3_PARAM_EXPORT_DECODER, "1.0")
        _add_param(allra, VST3_PARAM_DECODER_ORDER, order_norm)
        _add_param(allra, VST3_PARAM_USE_SN3D, "1.0")
        _add_param(allra, VST3_PARAM_WEIGHTS, weights_norm)
        _add_param(allra, VST3_PARAM_INPUT_ORDER, "0.0")
        _add_param(allra, VST3_PARAM_BYPASS, "0.0")
        _add_param(allra, VST3_PARAM_AUX, "0.0")
        _add_param(allra, VST3_PARAM_EXPORT_LAYOUT, "1.0")

        b64, raw_len, checksum = build_allra_vst3_state(
            layout, effective_order, layout.weights
        )
        _add_custom_data(allra, "VST3ComponentState", b64)
        _add_custom_data(allra, "VST3ComponentStateCheckSum", str(checksum))
        _add_custom_data(allra, "VST3ComponentStateSize", str(raw_len))
        return

    _add_param(allra, "-10000", "1")
    _add_standard_meta_params(allra)
    _add_param(allra, VST2_PARAM_INPUT_ORDER, "0.0")
    _add_param(allra, VST2_PARAM_USE_SN3D, "1.0")
    _add_param(allra, VST2_PARAM_DECODER_ORDER, order_norm)
    _add_param(allra, VST2_PARAM_EXPORT_DECODER, "1.0")
    _add_param(allra, VST2_PARAM_EXPORT_LAYOUT, "1.0")
    _add_param(allra, VST2_PARAM_WEIGHTS, weights_norm)

    b64, raw_len, checksum = build_allra_vst2_chunk(
        layout, effective_order, layout.weights
    )
    _add_custom_data(allra, "VSTChunk", b64)
    _add_custom_data(allra, "VSTChunkCompressed", "yes")
    _add_custom_data(allra, "VSTChunkSize", str(raw_len))
    _add_custom_data(allra, "VSTChunkSum", str(checksum))
    _add_custom_data(allra, "curProg", "0")


def _build_output_device_node(
    group: ET.Element,
    device_preset: AudioDevicePreset,
    custom_device_name: str,
    required_channels: int,
) -> int:
    """Append the target audio output device node and return its input channel count."""
    if device_preset == AudioDevicePreset.UNCONNECTED:
        return 0

    if device_preset == AudioDevicePreset.MADIFACE_XT:
        dev = ET.SubElement(
            group,
            "Bidule",
            {
                "id": OUTPUT_DEVICE_UID,
                "type": MADIFACE_DEVICE_TYPE,
                "displayName": MADIFACE_DEVICE_NAME,
                "processingMode": "process",
            },
        )
        ET.SubElement(dev, "Geometry", {"x": "320", "y": "-180", "w": "0", "h": "0"})
        _add_channel_config(dev, num_in=MADIFACE_IN_CHANNELS, num_out=MADIFACE_OUT_CHANNELS)
        _add_param(dev, BIDULE_PARAM_ENABLED, "1.0", "0", "0")
        _add_custom_data(dev, "DeviceName", MADIFACE_DEVICE_NAME)
        return MADIFACE_IN_CHANNELS

    num_in = max(MIN_OUTPUT_DEVICE_CHANNELS, required_channels)
    if device_preset == AudioDevicePreset.DEFAULT_OUTPUT:
        dev = ET.SubElement(
            group,
            "Bidule",
            {
                "id": OUTPUT_DEVICE_UID,
                "type": DEFAULT_AUDIO_OUTPUT_TYPE,
                "displayName": DEFAULT_AUDIO_OUTPUT_NAME,
                "processingMode": "process",
            },
        )
        ET.SubElement(dev, "Geometry", {"x": "320", "y": "-180", "w": "0", "h": "0"})
        _add_channel_config(dev, num_in=num_in, num_out=0)
        _add_param(dev, BIDULE_PARAM_ENABLED, "1.0", "0", "0")
        return num_in

    resolved_name = custom_device_name.strip() or DEFAULT_AUDIO_OUTPUT_NAME
    dev = ET.SubElement(
        group,
        "Bidule",
        {
            "id": OUTPUT_DEVICE_UID,
            "type": CUSTOM_AUDIO_OUTPUT_TYPE,
            "displayName": resolved_name,
            "processingMode": "process",
        },
    )
    ET.SubElement(dev, "Geometry", {"x": "320", "y": "-180", "w": "0", "h": "0"})
    _add_channel_config(dev, num_in=num_in, num_out=0)
    _add_param(dev, BIDULE_PARAM_ENABLED, "1.0", "0", "0")
    _add_custom_data(dev, "DeviceName", resolved_name)
    return num_in


def _add_link(
    group: ET.Element,
    producer_id: str,
    producer_ch: int,
    listener_id: str,
    listener_ch: int,
) -> None:
    ET.SubElement(
        group,
        "Link",
        {
            "producerId": producer_id,
            "producerChannel": str(producer_ch),
            "listenerId": listener_id,
            "listenerChannel": str(listener_ch),
        },
    )


def generate_bidule_file(
    wav_path: Path,
    ambisonic_channels: int,
    layout: AllraLayoutInfo,
    output_path: Path,
    device_preset: AudioDevicePreset = AudioDevicePreset.MADIFACE_XT,
    custom_device_name: str = "",
    channel_offset: int = 0,
    decoder_order: Optional[int] = None,
    loop_mode: LoopMode = LoopMode.ONCE,
    plugin_format: AllraPluginFormat = AllraPluginFormat.VST3,
) -> Path:
    """Generate a ready-to-launch .bidule layout wiring AudioFilePlayer -> AllRADecoder -> Output."""
    effective_order = (
        max(MIN_ALLRA_ORDER, min(MAX_ALLRA_ORDER, int(decoder_order)))
        if decoder_order and decoder_order > 0
        else layout.decoder_order
    )
    player_channels = select_player_channel_count(ambisonic_channels)
    safe_offset = max(0, int(channel_offset))

    board = ET.Element(
        "BoardLayout",
        {
            "xmlns:xsi": BIDULE_XSI_NS,
            "xsi:noNamespaceSchemaLocation": BIDULE_XSD_NAME,
            "scaleFactor": BIDULE_SCALE_FACTOR,
        },
    )
    ET.SubElement(board, "MediaPool")

    group = ET.SubElement(
        board,
        "BiduleGroup",
        {
            "id": ROOT_GROUP_UID,
            "displayName": "",
            "zoom": "1",
            "processingMode": "process",
            "version": "0.0",
        },
    )
    ET.SubElement(group, "Geometry", {"x": "100", "y": "80", "w": "1200", "h": "700"})
    _add_param(group, "-11", "0", "0", "1")
    _add_standard_meta_params(group)

    _build_player_node(group, wav_path, player_channels, loop_mode)
    _build_allra_node(group, layout, effective_order, plugin_format)

    required_out = layout.max_channel + safe_offset
    device_in_count = _build_output_device_node(
        group, device_preset, custom_device_name, required_out
    )

    # Wire Ambisonic channels from Audio File Player directly into AllRADecoder inputs.
    wired_in_channels = min(max(1, ambisonic_channels), player_channels, ALLRA_IO_CHANNELS)
    for ch in range(wired_in_channels):
        _add_link(group, PLAYER_MODULE_UID, ch, ALLRA_MODULE_UID, ch)

    # Wire only real (non-imaginary) speaker channels from AllRADecoder to audio output.
    if device_in_count > 0:
        for ch_one_based in layout.real_channels:
            src_ch = ch_one_based - 1
            dst_ch = src_ch + safe_offset
            if src_ch < 0 or src_ch >= ALLRA_IO_CHANNELS or dst_ch >= device_in_count:
                continue
            _add_link(group, ALLRA_MODULE_UID, src_ch, OUTPUT_DEVICE_UID, dst_ch)

    ET.indent(board, space="\t")
    xml_bytes = ET.tostring(board, encoding="ISO-8859-1", xml_declaration=False)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as fh:
        fh.write(BIDULE_XML_DECLARATION.encode("ascii"))
        fh.write(xml_bytes)

    return output_path


def launch_bidule_file(bidule_path: Path) -> Tuple[bool, str]:
    """Open a generated .bidule layout in Plogue Bidule on macOS."""
    if not bidule_path.exists():
        return False, f"Bidule file not found: {bidule_path}"

    if sys.platform != "darwin":
        return False, f"Auto-launch is only supported on macOS (generated: {bidule_path.name})."

    try:
        subprocess.Popen(
            ["open", str(bidule_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as err:
        return False, f"Failed to launch Bidule: {err}"

    return True, f"Launched {bidule_path.name} in Plogue Bidule."


def _db_to_linear_gain(gain_db: float, muted: bool) -> float:
    """Convert dB gain and mute state to Bidule MultiGain linear scale."""
    if muted:
        return 0.0
    lin = math.pow(10.0, float(gain_db) / 20.0)
    return max(0.0, min(BIDULE_MAX_LINEAR_GAIN, lin))


def build_multiencoder_vst3_state(
    objects: Sequence[Dict],
    osc_port: int,
    order: int = DEFAULT_SOUNDSCAPE_AMBI_ORDER,
) -> Tuple[str, int, int]:
    """Build encoded VST3ComponentState for IEM MultiEncoder initialized to live objects."""
    clamped_order = max(MIN_ALLRA_ORDER, min(MAX_ALLRA_ORDER, int(order)))
    root = ET.Element("MultiEncoder")
    ET.SubElement(root, "PARAM", {"id": "inputSetting", "value": f"{float(max(1, len(objects)))}"})
    ET.SubElement(root, "PARAM", {"id": "orderSetting", "value": f"{float(clamped_order)}"})
    ET.SubElement(root, "PARAM", {"id": "useSN3D", "value": "1.0"})

    for idx, obj in enumerate(objects):
        ET.SubElement(root, "PARAM", {"id": f"azimuth{idx}", "value": repr(float(obj.get("azimuth", 0.0)))})
        ET.SubElement(root, "PARAM", {"id": f"elevation{idx}", "value": repr(float(obj.get("elevation", 0.0)))})
        ET.SubElement(root, "PARAM", {"id": f"gain{idx}", "value": repr(float(obj.get("gain_db", 0.0)))})
        ET.SubElement(root, "PARAM", {"id": f"mute{idx}", "value": "1.0" if obj.get("muted") else "0.0"})

    ET.SubElement(
        root,
        "OSCConfig",
        {
            "ReceiverPort": str(int(osc_port)),
            "SenderIP": "",
            "SenderPort": "-1",
            "SenderOSCAddress": "/MultiEncoder/",
            "SenderInterval": "100",
        },
    )

    body = ET.tostring(root, encoding="unicode")
    xml_bytes = f'<?xml version="1.0" encoding="UTF-8"?> {body}'.encode("utf-8")
    raw = VC2_MAGIC + struct.pack("<I", len(xml_bytes)) + xml_bytes + VST3_JUCE_TRAILER
    return encode_bidule_chunk(raw)


def build_scenerotator_vst3_state(
    yaw_deg: float,
    osc_port: int,
) -> Tuple[str, int, int]:
    """Build encoded VST3ComponentState for IEM SceneRotator matching yaw and OSC port."""
    half_rad = math.radians(float(yaw_deg)) * 0.5
    qw = math.cos(half_rad)
    qz = math.sin(half_rad)

    root = ET.Element("SceneRotator", {"MidiDeviceName": "", "MidiDeviceScheme": "0"})
    params = (
        ("invertPitch", "0.0"),
        ("invertQuaternion", "0.0"),
        ("invertRoll", "0.0"),
        ("invertYaw", "0.0"),
        ("orderSetting", "0.0"),
        ("pitch", "0.0"),
        ("qw", repr(qw)),
        ("qx", "0.0"),
        ("qy", "0.0"),
        ("qz", repr(qz)),
        ("roll", "0.0"),
        ("rotationSequence", "1.0"),
        ("useSN3D", "1.0"),
        ("yaw", repr(float(yaw_deg))),
    )
    for param_id, value in params:
        ET.SubElement(root, "PARAM", {"id": param_id, "value": value})

    ET.SubElement(
        root,
        "OSCConfig",
        {
            "ReceiverPort": str(int(osc_port)),
            "SenderIP": "",
            "SenderPort": "-1",
            "SenderOSCAddress": "/SceneRotator/",
            "SenderInterval": "100",
        },
    )

    body = ET.tostring(root, encoding="unicode")
    xml_bytes = f'<?xml version="1.0" encoding="UTF-8"?> {body}'.encode("utf-8")
    raw = VC2_MAGIC + struct.pack("<I", len(xml_bytes)) + xml_bytes + VST3_JUCE_TRAILER
    return encode_bidule_chunk(raw)


def _add_multigain_node(
    group: ET.Element,
    uid: str,
    display_name: str,
    channels: int,
    linear_gain: float,
    pos_x: int,
    pos_y: int,
) -> int:
    """Append a Bidule MultiGain4 or MultiGain16 with ParameterLinks to master Param 3."""
    gain_size = 16 if channels > 4 else 4
    gain_type = "com.plogue.MultiGain16" if gain_size == 16 else "com.plogue.MultiGain4"
    node = ET.SubElement(
        group,
        "Bidule",
        {
            "id": uid,
            "type": gain_type,
            "displayName": display_name,
            "processingMode": "process",
        },
    )
    ET.SubElement(node, "Geometry", {"x": str(pos_x), "y": str(pos_y), "w": "0", "h": "0"})
    _add_channel_config(node, num_in=gain_size, num_out=gain_size)
    _add_gui(node, x=180, y=500, w=680, h=220, generic=True)
    _add_standard_meta_params(node)

    gain_val = f"{linear_gain:.6f}"
    for ch in range(gain_size):
        mute_id = str(1 + ch * 4)
        gain_id = str(3 + ch * 4)
        _add_param(node, mute_id, "0", "0", "1")
        _add_param(node, gain_id, gain_val, "0", str(BIDULE_MAX_LINEAR_GAIN))

    for ch in range(1, gain_size):
        ET.SubElement(
            group,
            "ParameterLink",
            {
                "producerId": uid,
                "producerParamId": "3",
                "listenerId": uid,
                "listenerParamId": str(3 + ch * 4),
            },
        )
    return gain_size


def _add_audio_player_node(
    group: ET.Element,
    uid: str,
    display_name: str,
    wav_path: Path,
    player_channels: int,
    loop_mode: LoopMode,
    pos_x: int,
    pos_y: int,
) -> None:
    player = ET.SubElement(
        group,
        "Bidule",
        {
            "id": uid,
            "type": f"com.plogue.AudioFileInput_{player_channels}",
            "displayName": display_name,
            "processingMode": "process",
        },
    )
    ET.SubElement(player, "Geometry", {"x": str(pos_x), "y": str(pos_y), "w": "0", "h": "0"})
    _add_channel_config(player, num_in=0, num_out=player_channels)
    _add_gui(player, x=60, y=60, w=320, h=235, generic=True)
    _add_standard_meta_params(player)
    _add_param(player, "0", str(wav_path.resolve()), "0", "0", locked="true", mutation="0")
    _add_param(player, "1", "0", "0", "1")
    _add_param(player, "3", "1" if loop_mode == LoopMode.LOOP else "0", "0", "1")
    _add_param(player, "4", "1.0", "0", "2")


def generate_soundscape_bidule_file(
    stem_specs: Sequence[Dict],
    bed_specs: Sequence[Dict],
    layout: AllraLayoutInfo,
    output_path: Path,
    multiencoder_osc_port: int,
    device_preset: AudioDevicePreset = AudioDevicePreset.MADIFACE_XT,
    custom_device_name: str = "",
    channel_offset: int = 0,
    decoder_order: Optional[int] = None,
    ambi_order: int = DEFAULT_SOUNDSCAPE_AMBI_ORDER,
) -> Path:
    """Generate a live soundscape .bidule: Mono Stems -> MultiEncoder + Beds -> AllRADecoder -> Output."""
    effective_order = (
        max(MIN_ALLRA_ORDER, min(MAX_ALLRA_ORDER, int(decoder_order)))
        if decoder_order and decoder_order > 0
        else layout.decoder_order
    )
    safe_offset = max(0, int(channel_offset))
    enc_order = max(MIN_ALLRA_ORDER, min(MAX_ALLRA_ORDER, int(ambi_order)))
    enc_channels = (enc_order + 1) * (enc_order + 1)

    board = ET.Element(
        "BoardLayout",
        {
            "xmlns:xsi": BIDULE_XSI_NS,
            "xsi:noNamespaceSchemaLocation": BIDULE_XSD_NAME,
            "scaleFactor": BIDULE_SCALE_FACTOR,
        },
    )
    ET.SubElement(board, "MediaPool")

    group = ET.SubElement(
        board,
        "BiduleGroup",
        {
            "id": ROOT_GROUP_UID,
            "displayName": "",
            "zoom": "1",
            "processingMode": "process",
            "version": "0.0",
        },
    )
    ET.SubElement(group, "Geometry", {"x": "80", "y": "60", "w": "1360", "h": "860"})
    _add_param(group, "-11", "0", "0", "1")
    _add_standard_meta_params(group)

    # 1. Mono stem Audio File Players -> IEM MultiEncoder VST3
    active_stems = [s for s in stem_specs if s.get("wav_path")]
    for idx, stem in enumerate(active_stems):
        stem_uid = f"UID_{STEM_UID_BASE + idx}"
        _add_audio_player_node(
            group=group,
            uid=stem_uid,
            display_name=str(stem["module_name"]),
            wav_path=Path(stem["wav_path"]),
            player_channels=1,
            loop_mode=LoopMode.LOOP,
            pos_x=-580,
            pos_y=360 - idx * 95,
        )
        _add_link(group, stem_uid, 0, MULTIENCODER_MODULE_UID, idx)

    enc = ET.SubElement(
        group,
        "Bidule",
        {
            "id": MULTIENCODER_MODULE_UID,
            "type": MULTIENCODER_VST3_TYPE,
            "displayName": MULTIENCODER_DISPLAY_NAME,
            "processingMode": "process",
        },
    )
    ET.SubElement(enc, "Geometry", {"x": "-260", "y": "160", "w": "0", "h": "0"})
    _add_channel_config(enc, num_in=ALLRA_IO_CHANNELS, num_out=ALLRA_IO_CHANNELS)
    _add_gui(enc, x=240, y=60, w=920, h=640, generic=False)
    _add_standard_meta_params(enc)
    enc_b64, enc_len, enc_csum = build_multiencoder_vst3_state(
        active_stems or [{"azimuth": 0.0, "elevation": 0.0, "gain_db": 0.0, "muted": False}],
        osc_port=multiencoder_osc_port,
        order=enc_order,
    )
    _add_custom_data(enc, "VST3ComponentState", enc_b64)
    _add_custom_data(enc, "VST3ComponentStateCheckSum", str(enc_csum))
    _add_custom_data(enc, "VST3ComponentStateSize", str(enc_len))

    for ch in range(min(enc_channels, ALLRA_IO_CHANNELS)):
        _add_link(group, MULTIENCODER_MODULE_UID, ch, ALLRA_MODULE_UID, ch)

    # 2. Soundbed Audio File Players -> MultiGain -> optional SceneRotator -> AllRADecoder
    for idx, bed in enumerate(bed_specs):
        wav_raw = bed.get("wav_path")
        if not wav_raw:
            continue
        bed_ch = max(1, int(bed.get("channels") or 2))
        player_ch = select_player_channel_count(bed_ch)
        player_uid = f"UID_{BED_PLAYER_UID_BASE + idx}"
        gain_uid = f"UID_{BED_GAIN_UID_BASE + idx}"
        rot_uid = f"UID_{BED_ROTATOR_UID_BASE + idx}"
        pos_y = -60 - idx * 170

        _add_audio_player_node(
            group=group,
            uid=player_uid,
            display_name=str(bed["player_name"]),
            wav_path=Path(wav_raw),
            player_channels=player_ch,
            loop_mode=bed.get("loop_mode", LoopMode.LOOP),
            pos_x=-580,
            pos_y=pos_y,
        )

        lin_gain = _db_to_linear_gain(float(bed.get("gain_db", 0.0)), bool(bed.get("muted")))
        gain_size = _add_multigain_node(
            group=group,
            uid=gain_uid,
            display_name=str(bed["gain_name"]),
            channels=bed_ch,
            linear_gain=lin_gain,
            pos_x=-340,
            pos_y=pos_y,
        )
        wired_bed_ch = min(bed_ch, gain_size, ALLRA_IO_CHANNELS)
        for ch in range(wired_bed_ch):
            _add_link(group, player_uid, ch, gain_uid, ch)

        if bed_ch >= 4:
            rot = ET.SubElement(
                group,
                "Bidule",
                {
                    "id": rot_uid,
                    "type": SCENEROTATOR_VST3_TYPE,
                    "displayName": SCENEROTATOR_DISPLAY_NAME,
                    "processingMode": "process",
                },
            )
            ET.SubElement(rot, "Geometry", {"x": "-120", "y": str(pos_y), "w": "0", "h": "0"})
            _add_channel_config(rot, num_in=ALLRA_IO_CHANNELS, num_out=ALLRA_IO_CHANNELS)
            _add_gui(rot, x=480, y=140, w=560, h=380, generic=False)
            _add_standard_meta_params(rot)
            rot_b64, rot_len, rot_csum = build_scenerotator_vst3_state(
                yaw_deg=float(bed.get("yaw_deg", 0.0)),
                osc_port=int(bed.get("rotator_port", 9004 + idx)),
            )
            _add_custom_data(rot, "VST3ComponentState", rot_b64)
            _add_custom_data(rot, "VST3ComponentStateCheckSum", str(rot_csum))
            _add_custom_data(rot, "VST3ComponentStateSize", str(rot_len))

            for ch in range(wired_bed_ch):
                _add_link(group, gain_uid, ch, rot_uid, ch)
                _add_link(group, rot_uid, ch, ALLRA_MODULE_UID, ch)
        else:
            # Non-Ambisonic stereo/mono bed feeds omni W channel(s) directly into decoder.
            for ch in range(wired_bed_ch):
                _add_link(group, gain_uid, ch, ALLRA_MODULE_UID, 0)

    # 3. IEM AllRADecoder VST3 -> Output Device (skipping imaginary speakers)
    _build_allra_node(group, layout, effective_order, AllraPluginFormat.VST3)
    required_out = layout.max_channel + safe_offset
    device_in_count = _build_output_device_node(
        group, device_preset, custom_device_name, required_out
    )
    if device_in_count > 0:
        for ch_one_based in layout.real_channels:
            src_ch = ch_one_based - 1
            dst_ch = src_ch + safe_offset
            if src_ch < 0 or src_ch >= ALLRA_IO_CHANNELS or dst_ch >= device_in_count:
                continue
            _add_link(group, ALLRA_MODULE_UID, src_ch, OUTPUT_DEVICE_UID, dst_ch)

    ET.indent(board, space="\t")
    xml_bytes = ET.tostring(board, encoding="ISO-8859-1", xml_declaration=False)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as fh:
        fh.write(BIDULE_XML_DECLARATION.encode("ascii"))
        fh.write(xml_bytes)

    return output_path
