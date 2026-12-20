"""Audio library discovery, mono stem normalization, and Ambisonic bed preview cache."""

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import threading
from typing import Any, Dict, List, Optional, Tuple

from config import (
    AUDIO_PREVIEW_CACHE_DIR,
    AUDIO_ROOT,
    AUDIO_SAMPLE_RATE,
    AudioAssetRole,
    BASE_DIR,
    BEDS_UPLOAD_DIR,
    CUSTOM_ICONS_DIR,
    DEFAULT_SOUND_OBJECTS,
    STEMS_UPLOAD_DIR,
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_ICON_EXTENSIONS,
    SoundObjectKind,
)


FFMPEG_BIN = "ffmpeg"
FFPROBE_BIN = "ffprobe"
AUDIO_ASSET_URL_PREFIX = "/audio_asset/"
CUSTOM_ICON_URL_PREFIX = "/custom_icons/"
MAX_PREVIEW_DIRECT_CHANNELS = 2
MIN_AMBISONIC_CHANNELS = 4
DIRECT_PREVIEW_CODECS: Tuple[str, ...] = ("pcm_s16le", "pcm_s24le")
NATALE_PACK_DIR = BASE_DIR / "Natale20DicembreZotech_Consegna_v5"
NATALE_VARIANTS: Tuple[Tuple[str, str, str], ...] = (
    ("natale_v5_b", "B_senza_glitch", "Natale v5 — B (Senza Glitch, 8 stems + 2 beds)"),
    ("natale_v5_a", "A_con_glitch", "Natale v5 — A (Con Glitch, 8 stems + 2 beds)"),
)
NATALE_OBJECT_COLORS: Tuple[str, ...] = (
    "#FFD166",
    "#FF99C8",
    "#72EFDD",
    "#48CAE4",
    "#A3E635",
    "#C77DFF",
    "#F77F00",
    "#FF6B35",
)
NATALE_OBJECT_KINDS: Tuple[SoundObjectKind, ...] = (
    SoundObjectKind.SLEIGH_BELLS,
    SoundObjectKind.CHOIR_PAD,
    SoundObjectKind.CHURCH_CARILLON,
    SoundObjectKind.MUSIC_BOX,
    SoundObjectKind.WAVE,
    SoundObjectKind.DIAMOND,
    SoundObjectKind.ORB,
    SoundObjectKind.SUNBURST,
)


@dataclass(frozen=True)
class AudioFileInfo:
    """Metadata and safe HTTP URL for a discovered or uploaded audio file."""

    asset_id: str
    label: str
    folder: str
    role: AudioAssetRole
    path: Path
    preview_url: str
    channels: int
    sample_rate: int
    duration_sec: float
    ambisonic_order: int

    def to_dict(self) -> Dict[str, Any]:
        """Serialize audio metadata for REST API responses."""
        return {
            "asset_id": self.asset_id,
            "label": self.label,
            "folder": self.folder,
            "role": self.role.value,
            "path": str(self.path),
            "preview_url": self.preview_url,
            "channels": self.channels,
            "sample_rate": self.sample_rate,
            "duration_sec": round(self.duration_sec, 2),
            "ambisonic_order": self.ambisonic_order,
        }


class AudioAssetRegistry:
    """Thread-safe registry mapping opaque asset IDs to resolved local audio paths."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._id_to_path: Dict[str, Path] = {}
        self._path_to_id: Dict[str, str] = {}

    def register(self, file_path: Path) -> str:
        """Register file_path and return a deterministic path-safe asset identifier."""
        resolved = file_path.resolve()
        key = str(resolved)
        with self._lock:
            existing = self._path_to_id.get(key)
            if existing:
                return existing

            digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
            safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", resolved.stem).strip("_")[:40]
            if not safe_stem:
                safe_stem = "audio"
            ext = resolved.suffix.lower() or ".wav"
            asset_id = f"{safe_stem}_{digest}{ext}"
            self._id_to_path[asset_id] = resolved
            self._path_to_id[key] = asset_id
            return asset_id

    def resolve(self, asset_id: str) -> Optional[Path]:
        """Look up the local Path for an opaque asset ID without allowing traversal."""
        clean = Path(str(asset_id or "")).name
        with self._lock:
            return self._id_to_path.get(clean)


_probe_cache_lock = threading.Lock()
_probe_cache: Dict[Tuple[str, int, int], Tuple[int, int, float, str]] = {}


def infer_ambisonic_order(channels: int) -> int:
    """Infer Ambisonic order from square ACN channel count, or 0 otherwise."""
    if channels < MIN_AMBISONIC_CHANNELS:
        return 0
    root = round(math.sqrt(channels))
    if root * root != channels:
        return 0
    return max(0, root - 1)


def probe_audio_file(path: Path) -> Tuple[int, int, float, str]:
    """Return (channels, sample_rate, duration_sec, codec_name) with mtime caching."""
    resolved = path.resolve()
    stat = resolved.stat()
    cache_key = (str(resolved), stat.st_size, int(stat.st_mtime))

    with _probe_cache_lock:
        cached = _probe_cache.get(cache_key)
    if cached is not None:
        return cached

    cmd = [
        FFPROBE_BIN,
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "format=duration:stream=codec_name,channels,sample_rate",
        "-of",
        "json",
        str(resolved),
    ]
    raw_out = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE)
    data = json.loads(raw_out)
    streams = data.get("streams") or []
    if not streams:
        raise ValueError(f"No audio stream found in {resolved.name}")

    stream = streams[0]
    channels = int(stream.get("channels") or 0)
    sample_rate = int(stream.get("sample_rate") or AUDIO_SAMPLE_RATE)
    codec_name = str(stream.get("codec_name") or "").lower()
    dur_raw = (data.get("format") or {}).get("duration") or "0"
    duration_sec = max(0.0, float(dur_raw))

    result = (channels, sample_rate, duration_sec, codec_name)
    with _probe_cache_lock:
        _probe_cache[cache_key] = result
    return result


def _run_ffmpeg(cmd: List[str]) -> Tuple[bool, str]:
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if proc.returncode == 0:
        return True, ""
    return False, (proc.stderr or "")[-600:]


def _sanitize_audio_stem(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem).strip("_")[:48]
    return stem or "audio"


def _file_fingerprint(path: Path) -> str:
    stat = path.resolve().stat()
    raw = f"{path.resolve()}|{stat.st_size}|{int(stat.st_mtime)}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:8]


def prepare_mono_stem_wav(
    src_path: Path,
    registry: AudioAssetRegistry,
    output_dir: Path = STEMS_UPLOAD_DIR,
) -> Tuple[Path, AudioFileInfo]:
    """Ensure a mono stem is a 48 kHz 24-bit mono PCM WAV ready for Bidule and Web Audio."""
    resolved = src_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Audio file not found: {resolved}")

    channels, sample_rate, duration_sec, codec_name = probe_audio_file(resolved)
    already_compliant = (
        resolved.suffix.lower() == ".wav"
        and channels == 1
        and sample_rate == AUDIO_SAMPLE_RATE
        and codec_name in DIRECT_PREVIEW_CODECS
    )
    if already_compliant:
        final_path = resolved
    else:
        output_dir.mkdir(parents=True, exist_ok=True)
        digest = _file_fingerprint(resolved)
        final_path = output_dir / f"{_sanitize_audio_stem(resolved.name)}_{digest}_mono.wav"
        if not final_path.exists():
            cmd = [
                FFMPEG_BIN,
                "-y",
                "-v",
                "error",
                "-i",
                str(resolved),
                "-ac",
                "1",
                "-ar",
                str(AUDIO_SAMPLE_RATE),
                "-c:a",
                "pcm_s24le",
                str(final_path),
            ]
            ok, err = _run_ffmpeg(cmd)
            if not ok:
                raise RuntimeError(f"Failed to normalize mono stem '{resolved.name}': {err}")
        channels, sample_rate, duration_sec, _ = probe_audio_file(final_path)

    asset_id = registry.register(final_path)
    info = AudioFileInfo(
        asset_id=asset_id,
        label=resolved.name,
        folder=final_path.parent.name,
        role=AudioAssetRole.MONO_STEM,
        path=final_path,
        preview_url=f"{AUDIO_ASSET_URL_PREFIX}{asset_id}",
        channels=channels,
        sample_rate=sample_rate,
        duration_sec=duration_sec,
        ambisonic_order=0,
    )
    return final_path, info


def _build_stereo_preview_wav(
    src_path: Path,
    channels: int,
    preview_dir: Path,
) -> Path:
    """Create a cached 48 kHz 16-bit stereo preview WAV for multi-channel/float beds."""
    preview_dir.mkdir(parents=True, exist_ok=True)
    digest = _file_fingerprint(src_path)
    preview_path = preview_dir / f"{_sanitize_audio_stem(src_path.name)}_{digest}_stereo_preview.wav"
    if preview_path.exists():
        return preview_path

    if channels >= MIN_AMBISONIC_CHANNELS:
        # Virtual cardioid stereo L/R decode from ACN W (c0) and Y (c1).
        pan_cmd = [
            FFMPEG_BIN,
            "-y",
            "-v",
            "error",
            "-i",
            str(src_path),
            "-filter_complex",
            "pan=stereo|c0=0.707*c0+0.5*c1|c1=0.707*c0-0.5*c1",
            "-ar",
            str(AUDIO_SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            str(preview_path),
        ]
        ok_pan, _ = _run_ffmpeg(pan_cmd)
        if ok_pan:
            return preview_path

    fallback_cmd = [
        FFMPEG_BIN,
        "-y",
        "-v",
        "error",
        "-i",
        str(src_path),
        "-ac",
        "2",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        str(preview_path),
    ]
    ok_fb, err_fb = _run_ffmpeg(fallback_cmd)
    if not ok_fb:
        raise RuntimeError(f"Failed to create stereo preview for '{src_path.name}': {err_fb}")
    return preview_path


def prepare_soundbed_audio(
    src_path: Path,
    registry: AudioAssetRegistry,
    output_dir: Path = BEDS_UPLOAD_DIR,
    preview_dir: Path = AUDIO_PREVIEW_CACHE_DIR,
) -> Tuple[Path, str, int, int, float]:
    """Prepare a soundbed WAV for Bidule (preserving channels) and browser preview URL."""
    resolved = src_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Soundbed file not found: {resolved}")

    channels, sample_rate, duration_sec, codec_name = probe_audio_file(resolved)

    # Keep workspace WAVs in place to avoid duplicating large multi-channel Ambisonic files.
    if resolved.suffix.lower() == ".wav" and sample_rate == AUDIO_SAMPLE_RATE:
        bidule_path = resolved
    else:
        output_dir.mkdir(parents=True, exist_ok=True)
        digest = _file_fingerprint(resolved)
        bidule_path = output_dir / f"{_sanitize_audio_stem(resolved.name)}_{digest}_{channels}ch.wav"
        if not bidule_path.exists():
            cmd = [
                FFMPEG_BIN,
                "-y",
                "-v",
                "error",
                "-i",
                str(resolved),
                "-ar",
                str(AUDIO_SAMPLE_RATE),
                "-c:a",
                "pcm_s24le",
                "-rf64",
                "auto",
                str(bidule_path),
            ]
            ok, err = _run_ffmpeg(cmd)
            if not ok:
                raise RuntimeError(f"Failed to convert soundbed '{resolved.name}': {err}")
        channels, sample_rate, duration_sec, codec_name = probe_audio_file(bidule_path)

    needs_stereo_preview = (
        channels > MAX_PREVIEW_DIRECT_CHANNELS
        or codec_name not in DIRECT_PREVIEW_CODECS
    )
    if needs_stereo_preview:
        preview_path = _build_stereo_preview_wav(bidule_path, channels, preview_dir)
    else:
        preview_path = bidule_path

    preview_id = registry.register(preview_path)
    preview_url = f"{AUDIO_ASSET_URL_PREFIX}{preview_id}"
    ambi_order = infer_ambisonic_order(channels)
    return bidule_path, preview_url, channels, ambi_order, duration_sec


def _scan_audio_folder(
    folder: Path,
    folder_label: str,
    role: AudioAssetRole,
    registry: AudioAssetRegistry,
) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    if not folder.exists() or not folder.is_dir():
        return results

    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith("._") or not entry.is_file():
            continue
        if entry.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
            continue
        try:
            channels, sample_rate, duration_sec, _ = probe_audio_file(entry)
        except (subprocess.SubprocessError, ValueError, OSError, json.JSONDecodeError):
            continue

        asset_id = registry.register(entry)
        info = AudioFileInfo(
            asset_id=asset_id,
            label=entry.name,
            folder=folder_label,
            role=role,
            path=entry.resolve(),
            preview_url=f"{AUDIO_ASSET_URL_PREFIX}{asset_id}",
            channels=channels,
            sample_rate=sample_rate,
            duration_sec=duration_sec,
            ambisonic_order=infer_ambisonic_order(channels),
        )
        results.append(info.to_dict())

    return results


def discover_custom_icons() -> List[Dict[str, str]]:
    """List uploaded custom icon images available for sound objects."""
    if not CUSTOM_ICONS_DIR.exists() or not CUSTOM_ICONS_DIR.is_dir():
        return []

    icons: List[Dict[str, str]] = []
    for entry in sorted(CUSTOM_ICONS_DIR.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith("._") or not entry.is_file():
            continue
        if entry.suffix.lower() not in SUPPORTED_ICON_EXTENSIONS:
            continue
        icons.append({
            "filename": entry.name,
            "url": f"{CUSTOM_ICON_URL_PREFIX}{entry.name}",
        })
    return icons


def discover_stem_packs() -> List[Dict[str, str]]:
    """Return available preset stem+soundbed packs present on disk."""
    packs: List[Dict[str, str]] = [
        {"id": "default_christmas_6", "label": "Default Christmas (6 synthetic stems)"},
    ]
    for pack_id, subdir, label in NATALE_VARIANTS:
        variant_dir = NATALE_PACK_DIR / subdir
        if (variant_dir / "STEMS_mono").is_dir():
            packs.append({"id": pack_id, "label": label})
    return packs


def discover_audio_library(registry: AudioAssetRegistry) -> Dict[str, Any]:
    """Scan all built-in, uploaded, and Natale v5 stem/soundbed folders."""
    stems: List[Dict[str, Any]] = []
    stems.extend(_scan_audio_folder(AUDIO_ROOT, "christmas_default", AudioAssetRole.MONO_STEM, registry))
    stems.extend(_scan_audio_folder(STEMS_UPLOAD_DIR, "uploaded_stems", AudioAssetRole.MONO_STEM, registry))

    beds: List[Dict[str, Any]] = []
    beds.extend(_scan_audio_folder(BEDS_UPLOAD_DIR, "uploaded_beds", AudioAssetRole.SOUNDBED, registry))

    for _, subdir, _ in NATALE_VARIANTS:
        base = NATALE_PACK_DIR / subdir
        stems.extend(_scan_audio_folder(base / "STEMS_mono", f"{subdir}/STEMS_mono", AudioAssetRole.MONO_STEM, registry))
        beds.extend(_scan_audio_folder(base / "BED_ambisonics", f"{subdir}/BED_ambisonics", AudioAssetRole.SOUNDBED, registry))
        beds.extend(_scan_audio_folder(base / "BED_stereo", f"{subdir}/BED_stereo", AudioAssetRole.SOUNDBED, registry))

    return {
        "stems": stems,
        "beds": beds,
        "icons": discover_custom_icons(),
        "packs": discover_stem_packs(),
    }


def _friendly_stem_label(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"^\d+[_-]+", "", stem)
    return stem.replace("_", " ").title()


def build_stem_pack_data(
    pack_id: str,
    registry: AudioAssetRegistry,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Build (objects_data, beds_data) ready to apply via EventStateStore.apply_stem_pack."""
    if pack_id == "default_christmas_6":
        objects_data: List[Dict[str, Any]] = []
        for spec in DEFAULT_SOUND_OBJECTS:
            wav_path = AUDIO_ROOT / spec.audio_file
            if wav_path.exists():
                asset_id = registry.register(wav_path)
                audio_url = f"{AUDIO_ASSET_URL_PREFIX}{asset_id}"
                audio_path = str(wav_path.resolve())
            else:
                audio_url = f"/audio/{spec.audio_file}"
                audio_path = ""
            objects_data.append({
                "object_id": spec.object_id,
                "name": spec.name,
                "kind": spec.kind,
                "color_hex": spec.color_hex,
                "audio_file": spec.audio_file,
                "audio_path": audio_path,
                "audio_url": audio_url,
                "azimuth_deg": spec.initial_azimuth_deg,
                "elevation_deg": spec.initial_elevation_deg,
                "gain_db": spec.initial_gain_db,
                "orbit_mode": spec.initial_orbit_mode,
                "orbit_speed_deg_s": spec.default_orbit_speed_deg_s,
            })
        return objects_data, []

    variant_match = next((v for v in NATALE_VARIANTS if v[0] == pack_id), None)
    if variant_match is None:
        raise ValueError(f"Unknown stem pack: {pack_id}")

    _, subdir, _ = variant_match
    variant_dir = NATALE_PACK_DIR / subdir
    stems_dir = variant_dir / "STEMS_mono"
    if not stems_dir.is_dir():
        raise FileNotFoundError(f"Stem pack folder not found: {stems_dir}")

    wav_files = sorted(
        (p for p in stems_dir.iterdir() if p.is_file() and not p.name.startswith("._") and p.suffix.lower() == ".wav"),
        key=lambda p: p.name.lower(),
    )[:8]

    objects_data = []
    count = max(1, len(wav_files))
    for idx, wav_path in enumerate(wav_files):
        asset_id = registry.register(wav_path)
        az = -180.0 + (360.0 / count) * idx
        el = 10.0 if (idx % 2 == 0) else -8.0
        objects_data.append({
            "object_id": f"natale_stem_{idx + 1}",
            "name": _friendly_stem_label(wav_path.name),
            "kind": NATALE_OBJECT_KINDS[idx % len(NATALE_OBJECT_KINDS)],
            "color_hex": NATALE_OBJECT_COLORS[idx % len(NATALE_OBJECT_COLORS)],
            "audio_file": wav_path.name,
            "audio_path": str(wav_path.resolve()),
            "audio_url": f"{AUDIO_ASSET_URL_PREFIX}{asset_id}",
            "azimuth_deg": round(az, 1),
            "elevation_deg": el,
            "gain_db": 0.0,
        })

    beds_data: List[Dict[str, Any]] = []
    beds_dir = variant_dir / "BED_ambisonics"
    if beds_dir.is_dir():
        bed_files = sorted(
            (p for p in beds_dir.iterdir() if p.is_file() and not p.name.startswith("._") and p.suffix.lower() == ".wav"),
            key=lambda p: p.name.lower(),
        )[:2]
        for idx, bed_path in enumerate(bed_files):
            bidule_path, preview_url, ch, order, dur = prepare_soundbed_audio(bed_path, registry)
            beds_data.append({
                "bed_id": f"bed_{idx + 1}",
                "audio_file": bed_path.name,
                "audio_path": str(bidule_path),
                "preview_url": preview_url,
                "channels": ch,
                "ambisonic_order": order,
                "duration_sec": dur,
            })

    return objects_data, beds_data
